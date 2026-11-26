# Start 3D HUB locally: http://localhost:8000
python -m pip install -q -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
