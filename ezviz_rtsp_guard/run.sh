#!/bin/sh
# HA copies the app options to /data/options.json; our code reads them from there.
export EZVIZ_DATA_DIR=/data
export EZVIZ_SDK_DIR=/config/sdk
mkdir -p /config/sdk
cd /app
exec python3 -u main.py
