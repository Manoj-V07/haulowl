"""Launch the combined runtime with the shared Windows-compatible loop."""

from haulowl.phase1.serve import serve

if __name__ == "__main__":
    serve("haulowl.phase4.api:create_app")
