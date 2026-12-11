"""Development crew with local evidence and role-scoped tools."""

import os

# CrewAI initializes event listeners on import.
os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")
os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
