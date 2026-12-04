#!/bin/bash
# Launch the FastAPI app using uvicorn.
uvicorn api.main:app --reload --host 0.0.0.0 --port 8000
