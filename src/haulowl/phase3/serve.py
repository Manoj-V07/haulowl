"""Run Loop A and the Driver Co-Pilot on the shared service runtime."""

from haulowl.phase1.serve import serve

if __name__ == "__main__":
    serve("haulowl.phase3.api:create_app")
