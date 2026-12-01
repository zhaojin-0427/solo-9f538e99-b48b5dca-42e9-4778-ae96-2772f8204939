"""本地开发入口：python run.py 后访问 http://localhost:8000"""
from regedit.web import create_app

app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000)
