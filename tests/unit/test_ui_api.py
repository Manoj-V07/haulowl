"""Integration tests for the HaulOwl UI operational read API and auth boundaries."""

import pytest
from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient

from haulowl.infra.incident_store import SQLiteIncidentStore
from haulowl.infra.lock_manager import SQLiteResourceLockManager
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
        locks=SQLiteResourceLockManager(":memory:"),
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


def test_staff_sign_in_issues_revocable_sessions_with_role_scoped_access(monkeypatch):
    monkeypatch.setenv("HAULOWL_DISPATCHER_USERNAME", "dispatch")
    monkeypatch.setenv("HAULOWL_DISPATCHER_PASSWORD", "dispatch-password")
    monkeypatch.setenv("HAULOWL_FLEET_OPERATOR_USERNAME", "fleet")
    monkeypatch.setenv("HAULOWL_FLEET_OPERATOR_PASSWORD", "fleet-password")
    app = make_test_app()

    with TestClient(app) as client:
        login_url = "/api/auth/login"
        dispatcher_login = {"role": "dispatcher", "username": "dispatch", "password": "dispatch-password"}
        assert client.post(login_url, json={**dispatcher_login, "password": "disp-secret"}).status_code == 401
        assert client.post(login_url, json={**dispatcher_login, "role": "fleet_operator"}).status_code == 401

        dispatcher = client.post(login_url, json=dispatcher_login)
        assert dispatcher.status_code == 200
        assert dispatcher.headers["cache-control"] == "no-store"
        session = dispatcher.json()
        assert session["role"] == "dispatcher"
        assert session["token"] not in (dispatcher_login["password"], "disp-secret")
        headers = {"Authorization": f"Bearer {session['token']}"}
        assert client.get("/api/dispatcher/overview", headers=headers).status_code == 200
        assert client.get("/dispatcher/risks", headers=headers).status_code == 200
        assert client.get("/dispatcher/audit-head", headers=headers).status_code == 200
        assert client.get("/incidents/unknown/plans", headers=headers).status_code == 404
        with client.websocket_connect("/api/dispatcher/ws", subprotocols=["haulowl.session", session["token"]]) as ws:
            assert ws.accepted_subprotocol == "haulowl.session"
            assert ws.receive_json()["event_type"] == "Connected"

        fleet = client.post(login_url, json={"role": "fleet_operator", "username": "Fleet", "password": "fleet-password"})
        assert fleet.status_code == 200
        fleet_token = fleet.json()["token"]
        fleet_headers = {"Authorization": f"Bearer {fleet_token}"}
        assert client.get("/api/dispatcher/vehicles", headers=fleet_headers).status_code == 200
        assert client.get("/api/dispatcher/overview", headers=fleet_headers).status_code == 401
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/api/dispatcher/ws", subprotocols=["haulowl.session", fleet_token]):
                pass

        assert client.post("/api/auth/logout", headers=headers).status_code == 204
        assert client.get("/api/dispatcher/overview", headers=headers).status_code == 401
        monkeypatch.setattr("haulowl.infra.staff_access.time", lambda: fleet.json()["expires_at"])
        assert client.get("/api/dispatcher/vehicles", headers=fleet_headers).status_code == 401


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


def test_staff_registration_and_chennai_bev_tanker_recovery():
    from datetime import datetime, timedelta, timezone

    app = make_test_app()
    with TestClient(app) as client:
        reg = client.post("/api/auth/register", json={
            "role": "dispatcher",
            "name": "Kanwal Kishore",
            "username": "kanwal",
            "password": "strong-password-1",
        })
        assert reg.status_code == 201, reg.text
        token = reg.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        assert reg.json()["role"] == "dispatcher"

        # Duplicate registration for the same role returns 409
        dup = client.post("/api/auth/register", json={
            "role": "dispatcher",
            "name": "Kanwal Kishore",
            "username": "kanwal",
            "password": "strong-password-1",
        })
        assert dup.status_code == 409

        # Same username can still register as fleet_operator
        fleet_reg = client.post("/api/auth/register", json={
            "role": "fleet_operator",
            "name": "Kanwal Kishore",
            "username": "kanwal",
            "password": "strong-password-1",
        })
        assert fleet_reg.status_code == 201

        # Can log in with the registered account
        login = client.post("/api/auth/login", json={
            "role": "dispatcher",
            "username": "kanwal",
            "password": "strong-password-1",
        })
        assert login.status_code == 200

        # Register a BEV Tanker at Chennai (13.0827, 80.2707) with 14h window -> feasible recovery plan
        deadline = (datetime.now(timezone.utc) + timedelta(hours=14)).isoformat()
        profile_res = client.put("/profiles/TN-66-AX-4307", headers=headers, json={
            "profile_id": "PROF-8839",
            "vehicle_id": "TN-66-AX-4307",
            "body_type": "TANKER",
            "powertrain": "BEV",
            "cargo": {
                "category": "INDUSTRIAL",
                "description": "Industrial liquid freight",
                "payload_weight_kg": 9000,
                "high_value_theft_sensitive": False,
            },
            "dimensions_weight": {
                "height_m": 3.8,
                "width_m": 2.5,
                "length_m": 9.6,
                "loaded_gvw_kg": 18500,
                "axle_count": 3,
            },
            "delivery_deadline": deadline,
            "safety_reserve": {
                "min_range_reserve_km": 30,
                "min_soc_reserve_pct": 15,
            },
            "charger_connectors": ["CCS2"],
            "preferred_language": "ta",
            "has_cargo_sensors": False,
        })
        assert profile_res.status_code == 200, profile_res.text

        # Trigger BEV range anomaly telemetry at Chennai
        ingest = client.post("/telemetry", headers={"Authorization": "Bearer ingest-secret"}, json={
            "vehicle_id": "TN-66-AX-4307",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "location": {"latitude": 13.0827, "longitude": 80.2707, "speed_kmh": 0, "heading_deg": 180},
            "ignition_on": True,
            "battery_soc_pct": 5,
            "estimated_range_km": 10,
        })
        assert ingest.status_code == 200, ingest.text

        incidents = client.get("/api/dispatcher/incidents", headers=headers).json()
        assert len(incidents) >= 1
        inc_id = incidents[0]["incident"]["incident_id"]
        detail = client.get(f"/api/dispatcher/incidents/{inc_id}", headers=headers).json()
        assert detail["planning"]["status"] == "READY_FOR_APPROVAL"
        assert detail["planning"]["recommendation"] is not None
        assert len(detail["catalog"]["providers"]) > 0


def test_driver_signup_with_truck_number_auto_offers_and_decline_reason(monkeypatch):
    from datetime import datetime, timedelta, timezone

    async def snap(points):
        return points, "test"

    monkeypatch.setattr("haulowl.ui_api.snap_waypoints_to_road", snap)
    dispatcher = {"Authorization": "Bearer disp-secret"}

    with TestClient(make_test_app()) as client:
        reg = client.post("/api/auth/drivers/register", json={
            "name": "Kanwal Kishore",
            "username": "kishore",
            "password": "strong-password-1",
            "vehicle_id": "tn66ax4307",
        })
        assert reg.status_code == 201, reg.text
        driver_headers = {"Authorization": f"Bearer {reg.json()['token']}"}

        acc = client.get("/api/driver-account", headers=driver_headers).json()
        assert acc["vehicle_id"] == "TN-66-AX-4307"

        # Dispatcher registers TN-66-AX-4307 and assigns a route WITHOUT specifying driver_username
        deadline = (datetime.now(timezone.utc) + timedelta(hours=14)).isoformat()
        ingest = {"Authorization": "Bearer ingest-secret"}
        assert client.put("/profiles/TN-66-AX-4307", headers=ingest, json={
            "profile_id": "PROF-TRUCK-1",
            "vehicle_id": "TN-66-AX-4307",
            "body_type": "DRY_VAN",
            "powertrain": "DIESEL",
            "cargo": {
                "category": "GENERAL_DRY",
                "description": "General commercial freight",
                "payload_weight_kg": 9000,
                "high_value_theft_sensitive": False,
            },
            "dimensions_weight": {
                "height_m": 3.8,
                "width_m": 2.5,
                "length_m": 9.6,
                "loaded_gvw_kg": 18500,
                "axle_count": 3,
            },
            "delivery_deadline": deadline,
            "safety_reserve": {"min_range_reserve_km": 30},
            "charger_connectors": [],
            "preferred_language": "en",
            "has_cargo_sensors": False,
        }).status_code == 200

        route_payload = {
            "route_id": "CHENNAI-MADURAI-TN-66-AX-4307",
            "origin": {"latitude": 13.0827, "longitude": 80.2707},
            "destination": {"latitude": 9.9252, "longitude": 78.1198},
            "origin_label": "Chennai",
            "destination_label": "Madurai",
        }
        assigned = client.put("/api/dispatcher/vehicles/TN-66-AX-4307/route", headers=dispatcher, json=route_payload)
        assert assigned.status_code == 200, assigned.text
        offer = assigned.json()["offer"]
        assert offer["status"] == "PENDING"
        assert offer["vehicle_id"] == "TN-66-AX-4307"
        assert offer["driver_username"] == "kishore"

        # Driver sees notification and declines with a reason
        acc_pending = client.get("/api/driver-account", headers=driver_headers).json()
        assert acc_pending["offer"]["trip_id"] == offer["trip_id"]
        assert any(n["kind"] == "trip_offer" and n["status"] == "PENDING" for n in acc_pending["notifications"])

        declined = client.post(
            f"/api/driver-account/offers/{offer['trip_id']}/decision",
            headers=driver_headers,
            json={"accepted": False, "reason": "Vehicle maintenance needed"},
        )
        assert declined.status_code == 200, declined.text
        declined_data = declined.json()
        assert declined_data["offer"]["status"] == "DECLINED"
        assert declined_data["offer"]["decline_reason"] == "Vehicle maintenance needed"

        # Dispatcher assigns again -> driver accepts -> trip starts
        assigned2 = client.put("/api/dispatcher/vehicles/TN-66-AX-4307/route", headers=dispatcher, json=route_payload)
        assert assigned2.status_code == 200
        offer2 = assigned2.json()["offer"]
        accepted = client.post(
            f"/api/driver-account/offers/{offer2['trip_id']}/decision",
            headers=driver_headers,
            json={"accepted": True},
        )
        assert accepted.status_code == 200
        assert accepted.json()["can_open_trip"] is True
        started = client.post("/api/driver/TN-66-AX-4307/trip/start", headers=driver_headers)
        assert started.status_code == 200
        assert started.json()["trip"]["status"] == "IN_PROGRESS"


def test_simulation_generates_feasible_bev_recovery_options():
    dispatcher = {"Authorization": "Bearer disp-secret"}
    with TestClient(make_test_app()) as client:
        sim = client.post("/api/simulation/run", headers=dispatcher, json={
            "scenario": "bev_range_drop",
            "include_safety_hazards": False,
            "assign_routes": True,
        })
        assert sim.status_code == 200, sim.text
        incidents = client.get("/api/dispatcher/incidents", headers=dispatcher).json()
        bev_inc = next(
            i for i in incidents
            if i["incident"]["vehicle_id"] == "TN-58-EV-2209"
            and i["incident"]["incident_domain"] == "ENERGY_RANGE_RISK"
        )
        detail = client.get(f"/api/dispatcher/incidents/{bev_inc['incident']['incident_id']}", headers=dispatcher).json()
        assert detail["planning"]["status"] == "READY_FOR_APPROVAL"
        assert detail["planning"]["recommendation"] is not None


def test_driver_and_dispatcher_reports_pause_trip_until_every_issue_is_resolved(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from time import monotonic, sleep

    async def snap(points):
        return points, "test"

    monkeypatch.setattr("haulowl.ui_api.snap_waypoints_to_road", snap)
    monkeypatch.setenv("HAULOWL_LIVE_ROUTE_SIMULATION", "1")
    dispatcher = {"Authorization": "Bearer disp-secret"}
    ingest = {"Authorization": "Bearer ingest-secret"}

    with TestClient(make_test_app()) as client:
        reg = client.post("/api/auth/drivers/register", json={
            "name": "Ravi",
            "username": "ravi",
            "password": "strong-password-1",
            "vehicle_id": "TN-33-BB-5678",
        })
        assert reg.status_code == 201
        driver_headers = {"Authorization": f"Bearer {reg.json()['token']}"}

        deadline = (datetime.now(timezone.utc) + timedelta(hours=6)).isoformat()
        assert client.put("/profiles/TN-33-BB-5678", headers=ingest, json={
            "profile_id": "PROF-RAVI",
            "vehicle_id": "TN-33-BB-5678",
            "body_type": "FLATBED",
            "powertrain": "DIESEL",
            "cargo": {"category": "GENERAL_DRY", "description": "Steel", "payload_weight_kg": 8000},
            "dimensions_weight": {"height_m": 3.5, "width_m": 2.4, "length_m": 9.0, "loaded_gvw_kg": 16000, "axle_count": 3},
            "delivery_deadline": deadline,
            "safety_reserve": {"min_range_reserve_km": 30},
            "charger_connectors": [],
            "preferred_language": "en",
            "has_cargo_sensors": False,
        }).status_code == 200

        assigned = client.put("/api/dispatcher/vehicles/TN-33-BB-5678/route", headers=dispatcher, json={
            "route_id": "CHN-VLR-5678",
            "origin": {"latitude": 13.0827, "longitude": 80.2707},
            "destination": {"latitude": 13.0827, "longitude": 80.2557},
        })
        assert assigned.status_code == 200
        trip_id = assigned.json()["offer"]["trip_id"]
        assert client.post(f"/api/driver-account/offers/{trip_id}/decision", headers=driver_headers, json={"accepted": True}).status_code == 200
        driver_url = "/api/driver/TN-33-BB-5678"
        dispatcher_report_url = "/api/dispatcher/vehicles/TN-33-BB-5678/report"

        def overview():
            return client.get(f"{driver_url}/overview", headers=driver_headers).json()

        pretrip_issue = {"text": "Load needs inspection", "reported_domain": "SECURITY_TAMPER"}
        assert client.post(dispatcher_report_url, headers=driver_headers, json=pretrip_issue).status_code == 401
        assert client.post(dispatcher_report_url, headers=dispatcher, json=pretrip_issue).status_code == 200
        pretrip_incident = overview()["open_incidents"][0]["incident_id"]
        before_start = client.post(f"/api/dispatcher/incidents/{pretrip_incident}/resolve", headers=dispatcher)
        assert before_start.status_code == 200, before_start.text
        assert before_start.json()["resumed"] is False
        assert overview()["route_simulation_status"] is None
        assert overview()["telemetry"]["last_tick"] is None

        assert client.post(f"{driver_url}/trip/start", headers=driver_headers).status_code == 200
        moving_gps = overview()["telemetry"]["gps"]
        assert moving_gps["speed_kmh"] == 60.0

        rep = client.post(f"{driver_url}/report", headers=driver_headers, json={
            "text": "Road blocked due to accident ahead",
            "language": "en",
            "reported_domain": "ROUTE_SAFETY_DELAY",
            "immobilized": False,
            "location": {"latitude": 12.9165, "longitude": 79.1325, "speed_kmh": 50},
        })
        assert rep.status_code == 200, rep.text
        stopped = overview()
        assert stopped["route_simulation_status"] == "PAUSED"
        stopped_gps = stopped["telemetry"]["gps"]
        assert stopped_gps["speed_kmh"] == 0.0
        assert stopped_gps["latitude"] == moving_gps["latitude"]
        assert stopped_gps["longitude"] == moving_gps["longitude"]
        driver_incident_id = stopped["open_incidents"][0]["incident_id"]

        second_report = client.post(dispatcher_report_url, headers=dispatcher, json={
            "text": "Seal inspection requested",
            "reported_domain": "SECURITY_TAMPER",
        })
        assert second_report.status_code == 200, second_report.text
        dispatcher_incident_id = next(
            inc["incident_id"] for inc in overview()["open_incidents"] if inc["incident_id"] != driver_incident_id
        )
        first_resolution = client.post(f"{driver_url}/incidents/{driver_incident_id}/resolve", headers=driver_headers)
        assert first_resolution.status_code == 200, first_resolution.text
        assert first_resolution.json()["incident"]["status"] == "CLOSED"
        assert first_resolution.json()["resumed"] is False

        ping = client.post(f"{driver_url}/telemetry", headers=driver_headers, json={
            "location": {"latitude": 12.9165, "longitude": 79.1325, "speed_kmh": 50},
        })
        assert ping.json()["disposition"] == "simulation_active"
        assert client.post(f"{driver_url}/trip/start", headers=driver_headers).status_code == 200
        sleep(3.1)
        assert overview()["telemetry"]["gps"] == stopped_gps

        resolved = client.post(f"/api/dispatcher/incidents/{dispatcher_incident_id}/resolve", headers=dispatcher)
        assert resolved.status_code == 200, resolved.text
        assert resolved.json()["incident"]["status"] == "CLOSED"
        assert resolved.json()["resumed"] is True
        resumed = overview()
        assert resumed["route_simulation_status"] == "MOVING"
        assert resumed["telemetry"]["gps"]["longitude"] < stopped_gps["longitude"]
        assert resumed["telemetry"]["gps"]["speed_kmh"] == 60.0

        assert client.post(dispatcher_report_url, headers=dispatcher, json=pretrip_issue).status_code == 200
        assert overview()["route_simulation_status"] == "PAUSED"
        last_incident = overview()["open_incidents"][0]["incident_id"]
        assert client.post(f"{driver_url}/incidents/{last_incident}/resolve", headers=driver_headers).json()["resumed"] is True

        arrival_deadline = monotonic() + 10
        arrived = overview()
        while arrived["route_simulation_status"] != "ARRIVED" and monotonic() < arrival_deadline:
            sleep(0.2)
            arrived = overview()
        assert arrived["route_simulation_status"] == "ARRIVED"
        assert arrived["telemetry"]["gps"]["latitude"] == 13.0827
        assert arrived["telemetry"]["gps"]["longitude"] == 80.2557
        assert arrived["telemetry"]["gps"]["speed_kmh"] == 0.0


def test_dispatcher_can_choose_and_approve_alternative_plan_with_local_gateway(monkeypatch):
    from datetime import datetime, timedelta, timezone

    monkeypatch.setenv("HAULOWL_LOCAL_BOOKING_GATEWAY", "1")
    dispatcher = {"Authorization": "Bearer disp-secret"}
    ingest = {"Authorization": "Bearer ingest-secret"}

    with TestClient(make_test_app()) as client:
        cfg = client.get("/api/auth/config").json()
        assert cfg["booking_gateway_configured"] is True

        deadline = (datetime.now(timezone.utc) + timedelta(hours=14)).isoformat()
        assert client.put("/profiles/TN-57-DV-1042", headers=ingest, json={
            "profile_id": "PROF-ALT-1042",
            "vehicle_id": "TN-57-DV-1042",
            "body_type": "DRY_VAN",
            "powertrain": "DIESEL",
            "cargo": {"category": "GENERAL_DRY", "description": "Goods", "payload_weight_kg": 7000},
            "dimensions_weight": {"height_m": 3.5, "width_m": 2.4, "length_m": 9.0, "loaded_gvw_kg": 16000, "axle_count": 3},
            "delivery_deadline": deadline,
            "safety_reserve": {"min_range_reserve_km": 30},
            "charger_connectors": [],
            "preferred_language": "en",
            "has_cargo_sensors": False,
        }).status_code == 200
        assert client.post("/telemetry", headers=ingest, json={
            "vehicle_id": "TN-57-DV-1042",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "location": {"latitude": 13.0827, "longitude": 80.2707, "speed_kmh": 0.0, "heading_deg": 180.0},
            "ignition_on": False,
            "fuel_level_liters": 120.0,
        }).status_code == 200
        assert client.post("/api/driver/TN-57-DV-1042/report", headers={"Authorization": "Bearer drv-secret-1"}, json={
            "text": "Engine won't restart on highway shoulder",
            "language": "en",
            "reported_domain": "MECHANICAL_BREAKDOWN",
            "immobilized": True,
            "location": {"latitude": 13.0827, "longitude": 80.2707, "speed_kmh": 0.0},
        }).status_code == 200

        incidents = client.get("/api/dispatcher/incidents", headers=dispatcher).json()
        inc = next(i for i in incidents if i["incident"]["vehicle_id"] == "TN-57-DV-1042")
        inc_id = inc["incident"]["incident_id"]
        detail = client.get(f"/api/dispatcher/incidents/{inc_id}", headers=dispatcher).json()
        alts = detail["planning"]["alternatives"]
        assert len(alts) >= 1
        chosen = alts[0]["plan_id"]

        approved = client.post(
            f"/incidents/{inc_id}/approve-plan",
            headers=dispatcher,
            json={"plan_id": chosen, "approved_backup_plan_ids": []},
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["plan_id"] == chosen
        assert len(approved.json()["bookings"]) >= 1


def test_start_trip_moves_along_path_and_driver_or_dispatcher_can_cancel(monkeypatch):
    from datetime import datetime, timedelta, timezone

    async def snap(points):
        return [points[0], points[0].model_copy(update={"longitude": 80.17}), points[-1]], "test"

    monkeypatch.setattr("haulowl.ui_api.snap_waypoints_to_road", snap)
    monkeypatch.setenv("HAULOWL_LIVE_ROUTE_SIMULATION", "1")
    dispatcher = {"Authorization": "Bearer disp-secret"}
    ingest = {"Authorization": "Bearer ingest-secret"}

    with TestClient(make_test_app()) as client:
        reg = client.post("/api/auth/drivers/register", json={
            "name": "Karthik",
            "username": "karthik",
            "password": "strong-password-1",
            "vehicle_id": "TN-22-CD-1111",
        })
        assert reg.status_code == 201
        driver_headers = {"Authorization": f"Bearer {reg.json()['token']}"}

        deadline = (datetime.now(timezone.utc) + timedelta(hours=6)).isoformat()
        assert client.put("/profiles/TN-22-CD-1111", headers=ingest, json={
            "profile_id": "PROF-KARTHIK",
            "vehicle_id": "TN-22-CD-1111",
            "body_type": "DRY_VAN",
            "powertrain": "DIESEL",
            "cargo": {"category": "GENERAL_DRY", "description": "Goods", "payload_weight_kg": 7000},
            "dimensions_weight": {"height_m": 3.5, "width_m": 2.4, "length_m": 9.0, "loaded_gvw_kg": 16000, "axle_count": 3},
            "delivery_deadline": deadline,
            "safety_reserve": {"min_range_reserve_km": 30},
            "charger_connectors": [],
            "preferred_language": "en",
            "has_cargo_sensors": False,
        }).status_code == 200

        route_payload = {
            "route_id": "CHN-VLR-1111",
            "origin": {"latitude": 13.0827, "longitude": 80.2707},
            "destination": {"latitude": 12.9165, "longitude": 79.1325},
        }
        assigned = client.put("/api/dispatcher/vehicles/TN-22-CD-1111/route", headers=dispatcher, json=route_payload)
        trip_id = assigned.json()["offer"]["trip_id"]
        assert client.post(f"/api/driver-account/offers/{trip_id}/decision", headers=driver_headers, json={"accepted": True}).status_code == 200

        # Before Start Trip: still ASSIGNED and no movement tick emitted yet
        ov_before = client.get("/api/driver/TN-22-CD-1111/overview", headers=driver_headers).json()
        assert ov_before["active_trip"]["status"] == "ASSIGNED"
        assert ov_before["route_simulation_status"] is None

        # Start Trip -> immediately moves truck along route
        assert client.post("/api/driver/TN-22-CD-1111/trip/start", headers=driver_headers).status_code == 200
        ov_started = client.get("/api/driver/TN-22-CD-1111/overview", headers=driver_headers).json()
        assert ov_started["active_trip"]["status"] == "IN_PROGRESS"
        assert ov_started["telemetry"]["gps"]["speed_kmh"] == 60.0
        assert ov_started["telemetry"]["gps"]["longitude"] < 80.2707
        assert ov_started["telemetry"]["gps"]["latitude"] == 13.0827

        # Driver cancels trip
        drv_cancel = client.post("/api/driver/TN-22-CD-1111/trip/cancel", headers=driver_headers, json={"reason": "Vehicle issue"})
        assert drv_cancel.status_code == 200, drv_cancel.text
        assert drv_cancel.json()["cancelled"] is True
        assert drv_cancel.json()["trip"]["status"] == "CANCELLED"

        # Dispatcher assigns another trip and cancels it before completion
        assigned2 = client.put("/api/dispatcher/vehicles/TN-22-CD-1111/route", headers=dispatcher, json=route_payload)
        assert assigned2.status_code == 200
        disp_cancel = client.post("/api/dispatcher/vehicles/TN-22-CD-1111/trip/cancel", headers=dispatcher, json={"reason": "Customer cancelled"})
        assert disp_cancel.status_code == 200, disp_cancel.text
        assert disp_cancel.json()["cancelled"] is True


def test_nearby_transfer_is_shared_and_only_one_pickup_can_be_offered():
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from haulowl.phase1.monitor import VehicleState
    from haulowl.schemas.events import GeoLocation
    from haulowl.schemas.incident import IncidentDomain

    app = make_test_app()
    staff = {"Authorization": "Bearer disp-secret"}
    with TestClient(app) as client:
        now = datetime.now(timezone.utc)
        incident, _ = app.state.incidents.open_or_correlate_incident(
            vehicle_id="TN-57-DV-1042", incident_domain=IncidentDomain.MECHANICAL_BREAKDOWN,
            summary="Transfer requested", latitude=10, longitude=78, timestamp=now,
        )
        key = incident.incident_id
        app.state.recovery.plans[key] = SimpleNamespace(recommendation=SimpleNamespace(workflow_type="TOW_AND_TRANSFER"))
        helpers = []
        for index, latitude in enumerate([10.01, 10.02, 12]):
            username = f"helper{index}"
            vid = f"TN-58-EV-220{index}"
            registered = client.post("/api/auth/drivers/register", json={
                "name": username, "username": username, "vehicle_id": vid, "password": "driver-password",
            })
            headers = {"Authorization": "Bearer " + registered.json()["token"]}
            helpers.append(headers)
            account = client.get("/api/driver-account", headers=headers).json()
            app.state.monitoring.vehicles[account["vehicle_id"]] = VehicleState(
                profile_id="test", gps=(now, GeoLocation(latitude=latitude, longitude=78)),
            )

        board_url = f"/api/dispatcher/transfers/{key}"
        board = client.get(board_url, headers=staff).json()
        assert [row["username"] for row in board["helpers"]] == ["helper0", "helper1"]
        assert client.get("/api/driver-account", headers=helpers[0]).json()["nearby_transfers"][0]["incident_id"] == key
        assert client.post(f"/api/dispatcher/transfer-notes/{key}", headers=staff, json={"message": "Use gate 2"}).is_success
        assert client.get(board_url, headers=staff).json()["notes"] == ["Use gate 2"]
        with ThreadPoolExecutor() as pool:
            volunteer = pool.submit(client.post, f"/api/driver-account/transfers/{key}", headers=helpers[0])
            nominated = pool.submit(client.post, board_url + "/helper1", headers=staff)
            assert sorted([volunteer.result().status_code, nominated.result().status_code]) == [200, 409]
        assert client.get(board_url, headers=staff).json()["assignment"]["status"] == "PENDING"
