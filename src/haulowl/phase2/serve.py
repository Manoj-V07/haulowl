"""Run Loop A on the event loop used by the Phase 1 adapters."""

from haulowl.phase1.serve import serve

if __name__ == "__main__":
    serve("haulowl.phase2.api:create_app")
