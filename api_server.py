"""
API Server Entry Point

Run the FastAPI server using uvicorn.
"""

import uvicorn
import os

if __name__ == "__main__":
    reload_enabled = os.getenv("PPA_DEV_RELOAD", "false").lower() == "true"
    uvicorn.run(
        "src.api:app",
        host="0.0.0.0",
        port=5000,
        reload=reload_enabled,
        log_level="info"
    )

