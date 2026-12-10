"""Integration tests for the HaulOwl UI operational read API and auth boundaries."""

from fastapi.testclient import TestClient

from haulowl.infra.incident_store import SQLiteIncidentStore
from haulowl.phase5.api import create_app
from haulowl.phase5.journal import Journal
from haulowl.phase5.observability import AuditedEventBus, TelemetryObserver


def make_test_app():
    incidents = SQLiteIncidentStore(":memory:")
    journal = Journal(":memory:")
    observer = TelemetryObserver(journal)
    bus = AuditedEventBus(observer)
    return create_app(
        incidents=incidents,
        journal=journal,
        observer=observer,
        bus=bus,
        dispatcher_token="disp-secret",
        fleet_ingest_token="ingest-secret",
        driver_tokens={"TN-57-DV-1042": "drv-secret-1", "TN-58-EV-2209": "drv-secret-2"},
    )


def test_auth_verify_and_role_isolation():
    app = make_test_app()
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok", "service": "haulowl"}

        cfg = client.get("/api/auth/config").json()
        assert cfg["dispatcher_configured"] is True
        assert cfg["journal_enabled"] is True
        assert "TN-57-DV-1042" in cfg["enrolled_driver_vehicles"]

        disp = client.post("/api/auth/verify", json={"token": "disp-secret", "role_hint": "dispatcher"})
        assert disp.status_code == 200
        assert disp.json()["role"] == "dispatcher"

        drv = client.post(
            "/api/auth/verify",
            json={"token": "drv-secret-1", "role_hint": "driver", "vehicle_id": "TN-57-DV-1042"},
        )
        assert drv.status_code == 200
        assert drv.json()["role"] == "driver"
        assert drv.json()["vehicle_id"] == "TN-57-DV-1042"

        bad = client.post(
            "/api/auth/verify",
            json={"token": "drv-secret-1", "role_hint": "driver", "vehicle_id": "TN-58-EV-2209"},
        )
        assert bad.status_code == 401

        # Driver cannot access dispatcher overview
        forbidden = client.get(
            "/api/dispatcher/overview",
            headers={"Authorization": "Bearer drv-secret-1"},
        )
        assert forbidden.status_code == 401


def test_simulation_populates_overview_incidents_agents_and_driver_scope():
    app = make_test_app()
    disp_headers = {"Authorization": "Bearer disp-secret"}
    drv_headers = {"Authorization": "Bearer drv-secret-1"}

    with TestClient(app) as client:
        sim = client.post(
            "/api/simulation/run",
            headers=disp_headers,
            json={"scenario": "all", "include_safety_hazards": True, "assign_routes": True},
        )
        assert sim.status_code == 200
        assert sim.json()["simulated"] is True

        overview = client.get("/api/dispatcher/overview", headers=disp_headers)
        assert overview.status_code == 200
        ov = overview.json()
        assert ov["kpis"]["total_vehicles"] == 3
        assert ov["kpis"]["open_incidents"] >= 3
        assert all(v["simulated"] is True for v in ov["vehicles"])

        incidents = client.get("/api/dispatcher/incidents", headers=disp_headers).json()
        assert len(incidents) >= 3
        first_id = incidents[0]["incident"]["incident_id"]

        detail = client.get(f"/api/dispatcher/incidents/{first_id}", headers=disp_headers)
        assert detail.status_code == 200
        assert len(detail.json()["timeline"]) >= 1

        agents = client.get("/api/dispatcher/agents", headers=disp_headers)
        assert agents.status_code == 200
        assert len(agents.json()["agents"]) == 9
        assert len(agents.json()["events"]) > 0

        audit = client.get("/api/dispatcher/audit-logs", headers=disp_headers)
        assert audit.status_code == 200
        assert audit.json()["verified"] is True
        assert audit.json()["records"] > 0

        resources = client.get("/api/dispatcher/resources", headers=disp_headers)
        assert resources.status_code == 200
        assert len(resources.json()["providers"]) > 0
        assert len(resources.json()["pois"]) > 0
        assert len(resources.json()["hazards"]) == 3

        # Driver scoped overview works for own vehicle, fails for another
        drv_ok = client.get("/api/driver/TN-57-DV-1042/overview", headers=drv_headers)
        assert drv_ok.status_code == 200
        assert drv_ok.json()["profile"]["vehicle_id"] == "TN-57-DV-1042"

        drv_denied = client.get("/api/driver/TN-58-EV-2209/overview", headers=drv_headers)
        assert drv_denied.status_code == 401

        # Dispatcher WebSocket supports browser query-param token
        with client.websocket_connect("/api/dispatcher/ws?token=disp-secret") as ws:
            msg = ws.receive_json()
            assert msg["event_type"] == "Connected"

        # Road snapping returns multi-point highway geometry even offline
        snap = client.post(
            "/api/routing/snap",
            headers=disp_headers,
            json={
                "waypoints": [
                    {"latitude": 10.3673, "longitude": 77.9803},
                    {"latitude": 9.9252, "longitude": 78.1198},
                ]
            },
        )
        assert snap.status_code == 200
        assert len(snap.json()["polyline"]) > 10

        # Simulation routes follow real highway curves rather than 4-point straight lines
        vehicles = client.get("/api/dispatcher/vehicles", headers=disp_headers).json()
        assert all(len(v["route"]["polyline"]) > 15 for v in vehicles)

        # Dispatcher can assign a road-snapped origin -> destination route directly
        assign = client.put(
            "/api/dispatcher/vehicles/TN-57-DV-1042/route",
            headers=disp_headers,
            json={
                "route_id": "SALEM-MADURAI-TEST",
                "origin": {"latitude": 11.6643, "longitude": 78.1460},
                "destination": {"latitude": 9.9252, "longitude": 78.1198},
                "full_range_km": 420,
                "origin_label": "Salem Hub",
                "destination_label": "Madurai Yard",
                "driver_notes": "Call dock manager on arrival",
            },
        )
        assert assign.status_code == 200
        assert assign.json()["route"]["route_id"] == "SALEM-MADURAI-TEST"
        assert len(assign.json()["route"]["polyline"]) >= 2
        assert assign.json()["trip"]["status"] == "ASSIGNED"
        assert assign.json()["trip"]["origin_label"] == "Salem Hub"

        # Driver WebSocket streams vehicle-scoped events
        with client.websocket_connect("/api/driver/TN-57-DV-1042/ws?token=drv-secret-1") as dws:
            hello = dws.receive_json()
            assert hello["event_type"] == "Connected"
            assert hello["vehicle_id"] == "TN-57-DV-1042"

        # Driver starts trip, sends GPS telemetry, reports a problem, and completes trip
        started = client.post(
            "/api/driver/TN-57-DV-1042/trip/start",
            headers=drv_headers,
            json={"notes": "Departed Salem Hub"},
        )
        assert started.status_code == 200
        assert started.json()["trip"]["status"] == "IN_PROGRESS"

        tel = client.post(
            "/api/driver/TN-57-DV-1042/telemetry",
            headers=drv_headers,
            json={
                "location": {"latitude": 10.50, "longitude": 78.00, "speed_kmh": 58, "heading_deg": 180},
                "fuel_level_liters": 120,
                "estimated_range_km": 320,
            },
        )
        assert tel.status_code == 200
        assert tel.json()["disposition"] == "processed"

        rep = client.post(
            "/api/driver/TN-57-DV-1042/report",
            headers=drv_headers,
            json={
                "text": "Rear left tire pressure drop near Karur bypass",
                "language": "en",
                "reported_domain": "MECHANICAL_BREAKDOWN",
                "immobilized": False,
                "roadside_hazard": False,
            },
        )
        assert rep.status_code == 200
        assert rep.json()["dispositions"] == ["processed"]

        drv_incidents = client.get("/api/driver/TN-57-DV-1042/incidents", headers=drv_headers)
        assert drv_incidents.status_code == 200
        assert len(drv_incidents.json()) >= 1

        completed = client.post(
            "/api/driver/TN-57-DV-1042/trip/complete",
            headers=drv_headers,
            json={
                "pod_reference": "POD-8841",
                "completion_notes": "Delivered intact at Madurai Yard",
                "odometer_km": 14820.5,
                "location": {"latitude": 9.9252, "longitude": 78.1198, "speed_kmh": 0},
            },
        )
        assert completed.status_code == 200
        assert completed.json()["trip"]["status"] == "COMPLETED"
        assert completed.json()["trip"]["pod_reference"] == "POD-8841"

        drv_after = client.get("/api/driver/TN-57-DV-1042/overview", headers=drv_headers).json()
        assert drv_after["active_trip"] is None
        assert drv_after["recent_trips"][0]["status"] == "COMPLETED"

        # Dispatcher can dynamically issue a driver token for any registered vehicle
        tok_resp = client.post(
            "/api/dispatcher/vehicles/TN-57-DV-1042/driver-token",
            headers=disp_headers,
            json={"token": "drv-custom-999"},
        )
        assert tok_resp.status_code == 200
        assert tok_resp.json()["driver_token"] == "drv-custom-999"


def test_routes_and_last_telemetry_persist_across_restart(tmp_path):
    db_path = tmp_path / "haulowl_persist.db"
    disp_headers = {"Authorization": "Bearer disp-secret"}

    app1 = create_app(
        incidents=SQLiteIncidentStore(db_path),
        journal=Journal(":memory:"),
        observer=TelemetryObserver(Journal(":memory:")),
        bus=AuditedEventBus(TelemetryObserver(Journal(":memory:"))),
        dispatcher_token="disp-secret",
    )
    with TestClient(app1) as client1:
        sim = client1.post(
            "/api/simulation/run",
            headers=disp_headers,
            json={"scenario": "diesel_dry_van_dindigul", "assign_routes": True},
        )
        assert sim.status_code == 200

    # Simulate a fresh backend restart sharing only the SQLite file
    app2 = create_app(
        incidents=SQLiteIncidentStore(db_path),
        journal=Journal(":memory:"),
        observer=TelemetryObserver(Journal(":memory:")),
        bus=AuditedEventBus(TelemetryObserver(Journal(":memory:"))),
        dispatcher_token="disp-secret",
    )
    with TestClient(app2) as client2:
        vehicles = client2.get("/api/dispatcher/vehicles", headers=disp_headers).json()
        assert len(vehicles) == 1
        v = vehicles[0]
        assert v["telemetry"] is not None
        assert v["telemetry"]["gps"] is not None
        assert v["route"] is not None
        assert len(v["route"]["polyline"]) > 10

def test_registered_driver_can_decline_and_accept_dispatch_offers(monkeypatch):
    async def snap(points):
        return points, "test"

    monkeypatch.setattr("haulowl.ui_api.snap_waypoints_to_road", snap)
    app = make_test_app()
    dispatcher = {"Authorization": "Bearer disp-secret"}
    vehicle_id = "TN-57-DV-1042"
    assignment_url = f"/api/dispatcher/vehicles/{vehicle_id}/route"
    route = {
        "route_id": "TEST-ROUTE",
        "origin": {"latitude": 10.37, "longitude": 77.98},
        "destination": {"latitude": 9.93, "longitude": 78.12},
        "driver_username": "new-driver",
    }

    with TestClient(app) as client:
        assert client.post("/api/simulation/run", headers=dispatcher, json={
            "scenario": "all", "include_safety_hazards": False, "assign_routes": False,
        }).status_code == 200
        registration = {"username": "New-Driver", "name": "New Driver", "password": "test-password"}
        response = client.post("/api/auth/drivers/register", json=registration)
        assert response.status_code == 201, response.text
        initial_token = response.json()["token"]
        assert client.post("/api/auth/drivers/register", json=registration).status_code == 409

        credentials = {"username": "new-driver", "password": "test-password"}
        assert client.post("/api/auth/drivers/login", json={**credentials, "password": "bad-password"}).status_code == 401
        login = client.post("/api/auth/drivers/login", json=credentials)
        assert login.status_code == 200
        driver = {"Authorization": "Bearer " + login.json()["token"]}
        assert client.get("/api/driver-account", headers={"Authorization": f"Bearer {initial_token}"}).status_code == 401
        assert client.get("/api/dispatcher/drivers", headers=driver).status_code == 401
        assert client.get("/api/dispatcher/drivers", headers=dispatcher).json() == [
            {"username": "new-driver", "name": "New Driver", "offer": None},
        ]

        result = client.put(assignment_url, headers=dispatcher, json=route)
        assert result.status_code == 200, result.text
        offer = result.json()["offer"]
        assert offer["status"] == "PENDING"
        assert client.get("/api/driver-account", headers=driver).json()["offer"] == offer
        assert client.post(f"/api/driver/{vehicle_id}/trip/start", headers=driver).status_code == 401
        assert client.put(assignment_url, headers=dispatcher, json=route).status_code == 409
        decision_url = f"/api/driver-account/offers/{offer['trip_id']}/decision"
        other = client.post("/api/auth/drivers/register", json={**registration, "username": "other-driver"})
        other_driver = {"Authorization": "Bearer " + other.json()["token"]}
        assert client.post(decision_url, headers=other_driver, json={"accepted": True}).status_code == 404
        declined = client.post(decision_url, headers=driver, json={"accepted": False})
        assert declined.json()["offer"]["status"] == "DECLINED"
        assert client.post(decision_url, headers=driver, json={"accepted": True}).status_code == 409

        next_offer = client.put(assignment_url, headers=dispatcher, json=route).json()["offer"]
        decision_url = f"/api/driver-account/offers/{next_offer['trip_id']}/decision"
        accepted = client.post(decision_url, headers=driver, json={"accepted": True})
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["can_open_trip"] is True
        code_url = f"/api/dispatcher/vehicles/{vehicle_id}/trips/{next_offer['trip_id']}/code"
        assert client.post(code_url, headers=dispatcher).status_code == 409
        driver_rows = client.get("/api/dispatcher/drivers", headers=dispatcher).json()
        assert next(row["offer"]["status"] for row in driver_rows if row["username"] == "new-driver") == "ACCEPTED"
        assert client.post(decision_url, headers=driver, json={"accepted": True}).json() == accepted.json()
        assert client.get("/api/driver/TN-58-EV-2209/overview", headers=driver).status_code == 401

        trip = client.post(f"/api/driver/{vehicle_id}/trip/start", headers=driver).json()["trip"]
        assert trip["trip_id"] == next_offer["trip_id"]
        assert trip["status"] == "IN_PROGRESS"
        assert client.post(f"/api/driver/{vehicle_id}/trip/complete", headers=driver).status_code == 200
        account_after = client.get("/api/driver-account", headers=driver).json()
        assert account_after["can_open_trip"] is False
        assert len(account_after["trip_history"]) == 1
        assert account_after["trip_history"][0]["trip_id"] == next_offer["trip_id"]
        assert account_after["trip_history"][0]["status"] == "COMPLETED"
        assert len(account_after["notifications"]) >= 1
        assert client.post("/api/auth/drivers/logout", headers=driver).status_code == 204
        assert client.get("/api/driver-account", headers=driver).status_code == 401


def test_trip_code_grants_access_only_to_the_active_trip(monkeypatch):
    async def snap(points):
        return points, "test"

    monkeypatch.setattr("haulowl.ui_api.snap_waypoints_to_road", snap)
    dispatcher = {"Authorization": "Bearer disp-secret"}
    vehicle_id = "TN-57-DV-1042"
    dispatch_url = f"/api/dispatcher/vehicles/{vehicle_id}"
    driver_url = f"/api/driver/{vehicle_id}"
    redeem_url = "/api/driver/trip-code/redeem"
    route = {
        "route_id": "TEST-ROUTE",
        "origin": {"latitude": 10.37, "longitude": 77.98},
        "destination": {"latitude": 9.93, "longitude": 78.12},
    }
    trip_code_request = {"vehicle_id": vehicle_id.lower(), "trip_code": "0000-0000-0000-0000"}

    with TestClient(make_test_app()) as client:
        assert client.post("/api/simulation/run", headers=dispatcher, json={
            "scenario": "all", "include_safety_hazards": False, "assign_routes": False,
        }).status_code == 200
        assignment = client.put(f"{dispatch_url}/route", headers=dispatcher, json=route)
        assert assignment.status_code == 200, assignment.text
        trip = assignment.json()["trip"]
        code_url = f"{dispatch_url}/trips/{trip['trip_id']}/code"
        assert client.post(code_url).status_code == 401
        sharing = client.post(code_url, headers=dispatcher)
        assert sharing.status_code == 200, sharing.text
        assert sharing.headers["Cache-Control"] == "no-store"
        code = sharing.json()["trip_code"]
        assert client.post(code_url, headers=dispatcher).json()["trip_code"] == code
        assert client.post(redeem_url, json=trip_code_request).status_code == 401
        assert client.post(redeem_url, json={"vehicle_id": "TN-58-EV-2209", "trip_code": code}).status_code == 401

        redeemed = client.post(redeem_url, json={**trip_code_request, "trip_code": code.lower().replace("-", " ")})
        assert redeemed.status_code == 200, redeemed.text
        token = redeemed.json()["token"]
        assert token != code
        driver = {"Authorization": f"Bearer {token}"}
        assert client.post("/api/auth/verify", json={
            "role_hint": "driver", "vehicle_id": vehicle_id, "token": token,
        }).status_code == 200
        overview = client.get(f"{driver_url}/overview", headers=driver)
        assert overview.json()["active_trip"]["trip_id"] == trip["trip_id"]
        assert code not in overview.text
        assert client.get("/api/driver/TN-58-EV-2209/overview", headers=driver).status_code == 401
        with client.websocket_connect(f"{driver_url}/ws?token={token}") as socket:
            assert socket.receive_json()["vehicle_id"] == vehicle_id

        replacement = client.put(f"{dispatch_url}/route", headers=dispatcher, json=route).json()["trip"]
        assert client.post(code_url, headers=dispatcher).status_code == 409
        assert client.post(redeem_url, json={**trip_code_request, "trip_code": code}).status_code == 401
        assert client.get(f"{driver_url}/overview", headers=driver).status_code == 401
        next_code = client.post(f"{dispatch_url}/trips/{replacement['trip_id']}/code", headers=dispatcher).json()["trip_code"]
        next_request = {**trip_code_request, "trip_code": next_code}
        next_token = client.post(redeem_url, json=next_request).json()["token"]
        next_driver = {"Authorization": f"Bearer {next_token}"}
        assert client.post(f"{driver_url}/trip/start", headers=next_driver).status_code == 200
        assert client.post(f"{driver_url}/trip/complete", headers=next_driver).status_code == 200
        assert client.post(redeem_url, json=next_request).status_code == 401
        assert client.get(f"{driver_url}/overview", headers=next_driver).status_code == 401
