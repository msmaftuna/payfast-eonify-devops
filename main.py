"""Start the app with one command:  python main.py"""

import os

import uvicorn

from app.observability import configure_logging

if __name__ == "__main__":
    configure_logging(os.getenv("LOG_LEVEL", "INFO"))
    uvicorn.run(
        "app.main:app",
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "8000")),
        proxy_headers=True,
        log_config=None,  # keep our JSON log format for uvicorn's own messages too
    )
