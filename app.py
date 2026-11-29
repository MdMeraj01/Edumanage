import os
from app import create_app

app = create_app()

if __name__ == "__main__":
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "5000"))
    if not app.debug:
        try:
            from waitress import serve
            serve(app, host=host, port=port, threads=int(os.getenv("SERVER_THREADS", "32")), connection_limit=1000)
        except ImportError:
            app.run(host=host, port=port, threaded=True)
    else:
        app.run(host=host, port=port, threaded=True)
