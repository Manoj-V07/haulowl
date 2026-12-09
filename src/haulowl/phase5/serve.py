"""Launch all nine agents with the verification and resilience controls."""

from haulowl.phase1.serve import serve

if __name__ == "__main__":
    serve("haulowl.phase5.api:create_app")
