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
