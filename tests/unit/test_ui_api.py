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
