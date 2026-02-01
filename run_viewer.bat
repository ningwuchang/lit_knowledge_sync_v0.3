@echo off
setlocal
cd /d %~dp0
streamlit run src\lit\db_table_viewer.py --server.address 127.0.0.1 --server.port 8502
endlocal
