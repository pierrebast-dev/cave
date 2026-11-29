import os

# In-memory SQLite for every test module (must be set before ogi.config is imported).
os.environ["OGI_DB_PATH"] = ":memory:"
os.environ["OGI_USE_SQLITE"] = "true"

# Tests drive the AI investigator orchestrator explicitly; the background poll
# loop started by the app lifespan would race them for agent steps.
os.environ.setdefault("OGI_AGENT_WORKER_ENABLED", "false")
# Fixed test-only Fernet key so no .ogi_secret_key file is written next to the DB.
os.environ.setdefault("OGI_API_KEY_ENCRYPTION_KEY", "k0f97udxEhQ4duzTQESsQNmjUG74U7SMiFd7LrD0WBE=")
os.environ.setdefault("OGI_API_TOKEN", "")
# httpx tests use base_url http://test, TestClient uses "testserver".
os.environ.setdefault("OGI_ALLOWED_HOSTS", "localhost,127.0.0.1,test,testserver")
