import pyodbc
from contextlib import contextmanager

# Bọc an toàn để không bị crash nếu máy chưa có SAP RFC SDK / pyrfc
try:
    import pyrfc
except ImportError:
    pyrfc = None

# Cấu hình CSDL SQL Server
SQL_SERVER_CONFIG = (
    "DRIVER={ODBC Driver 17 for SQL Server};"
    "SERVER=127.0.0.1;"
    "DATABASE=HPP.v2026test;"
    "UID=sa;"
    "PWD=TruongValQua@;"
)

# Cấu hình kết nối SAP S/4HANA
SAP_R3_CONFIG = {
    "ashost": "172.20.18.165",
    "sysnr": "00",
    "client": "200",
    "user": "VNIF02",
    "passwd": "vqinit",
    "lang": "EN"
}

@contextmanager
def get_db_connection():
    conn = pyodbc.connect(SQL_SERVER_CONFIG)
    try:
        yield conn
    finally:
        conn.close()

def get_sap_connection():
    if pyrfc is None:
        print("[THÔNG BÁO]: Chưa có thư viện 'pyrfc', hệ thống tự động chạy chế độ Local SQL Server.")
        return None
    try:
        conn = pyrfc.Connection(**SAP_R3_CONFIG)
        return conn
    except Exception as e:
        print(f"[SAP CONNECTION ERROR]: {e}")
        return None