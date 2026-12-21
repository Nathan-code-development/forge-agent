#!/bin/sh
# start / stop the Tuji backend
APP=tuji-backend.jar
PORT=8080
case "$1" in
  start) nohup java -jar $APP --server.port=$PORT > tuji.log 2>&1 & ;;
  stop)  pkill -f $APP ;;
  status) curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:$PORT/api/health ;;
esac
