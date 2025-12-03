"""
API Server Entry Point

Run the FastAPI server using uvicorn.
"""

import uvicorn

if __name__ == "__main__":
    uvicorn.run(
        "src.api:app",
        host="0.0.0.0",
        port=5000,
        reload=True,  # Enable auto-reload for development
        log_level="info"
    )

