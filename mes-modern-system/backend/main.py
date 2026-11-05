from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from database import get_db_connection, get_sap_connection
from models import LoginRequest, StartWorkRequest, CompleteWorkRequest
import datetime

app = FastAPI(title="HPP/MES Manufacturing API System", version="2.0")

# Cấp quyền CORS để Frontend gọi trực tiếp
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 1. API: ĐĂNG NHẬP NHÂN VIÊN (Kiểm tra cả mã mới 89... và mã cũ V.../F...)
@app.post("/api/auth/login")
def login(req: LoginRequest):
    emp_input = req.emp_code.strip().upper()
    with get_db_connection() as conn:
        cursor = conn.cursor()
        sql = """
            SELECT [社員コード], [氏名], [マスタ更新権限区分] 
            FROM [dbo].[社員マスタ] 
            WHERE ([社員コード] = ? OR [氏名カナ] = ?) AND [削除区分] = 0
        """
        cursor.execute(sql, (emp_input, emp_input))
        row = cursor.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Mã nhân viên không tồn tại trong CSDL!")
        
        return {
            "success": True,
            "emp_code": row[0],
            "emp_name": row[1],
            "is_admin": row[2] == "1"
        }

# Cập nhật trong backend/main.py ở API scan_order:
# 2. API: QUÉT MÃ CHỈ THỊ (ĐẦY ĐỦ THÔNG TIN LỆNH + BOM + ROUTING THEO LOGIC VBA)
@app.get("/api/orders/scan")
def scan_order(barcode: str, kotei_code: str = "A3010"):
    raw_scan = barcode.strip().upper()
    order_no = ""
    lot_no = ""

    # Tiền xử lý định dạng barcode theo chuẩn VBA
    if raw_scan.startswith("89"):
        order_no = raw_scan.zfill(12)
    elif raw_scan.startswith("A"):
        lot_no = raw_scan[-10:]
    else:
        order_no = "89" + raw_scan.zfill(10)

    order_data = None
    bom_list = []
    routing_list = []
    sap_connected = False

    # --- NHÁNH 1: GỌI SAP RFC Z_PVN_0003 ---
    sap_conn = get_sap_connection()
    if sap_conn:
        try:
            import_params = {
                "I_WERKS": "890",
                "I_ZLOCALSYSID": "890S001",
                "I_ZRROUTING": "X",
                "I_ZRBOM": "X"
            }
            if lot_no:
                import_params["I_CHARG"] = lot_no
            else:
                import_params["I_AUFNR"] = order_no

            result = sap_conn.call("Z_PVN_0003", **import_params)
            sap_conn.close()
            sap_connected = True

            t_order = result.get("T_ORDER", [])
            if t_order:
                raw_ord = t_order[0]
                order_data = {
                    "source": "SAP_S4",
                    "order_no": raw_ord.get("AUFNR", "").strip(),
                    "lot_no": raw_ord.get("CHARG", "").strip() or lot_no or raw_ord.get("AUFNR", "")[-10:],
                    "item_code": raw_ord.get("MATNR", "").strip(),
                    "item_name": raw_ord.get("MAKTX", "").strip(),
                    "size_text": raw_ord.get("GROES", "").strip(),
                    "material_text": raw_ord.get("WRKST", "").strip(),
                    "drawing_no": raw_ord.get("ZEINR", "").strip(),
                    "plan_qty": float(raw_ord.get("GAMNG", 0)),
                    "unit": raw_ord.get("GMEIN", "PC").strip(),
                    "status": raw_ord.get("ISTAT", "").strip()
                }

                # Đọc danh sách BOM từ SAP
                for b in result.get("T_BOM", []):
                    qty = float(b.get("ERFMG") or b.get("BDMNG") or 0)
                    unit = b.get("ERFME") or b.get("MEINS") or "PC"
                    bom_list.append({
                        "pos_no": b.get("POSNR", "").strip(),
                        "category": b.get("POSTP", "").strip(),
                        "mat_code": b.get("MATNR", "").strip(),
                        "mat_name": b.get("MAKTX", "").strip(),
                        "qty": abs(qty),
                        "unit": unit.strip(),
                        "storage_loc": b.get("LGORT", "").strip(),
                        "vornr": b.get("VORNR", "").strip()
                    })

                # Đọc danh sách Routing từ SAP
                for r in result.get("T_ROUTING", []):
                    routing_list.append({
                        "vornr": r.get("VORNR", "").strip(),
                        "work_center": r.get("ARBPL", "").strip(),
                        "kotei_code": r.get("KTSCH", "").strip(),
                        "kotei_name": r.get("LTXA1", "").strip()
                    })
        except Exception as ex:
            print(f"[SAP RFC Error]: {ex}")

    # --- NHÁNH 2: NẾU SAP KHÔNG TRẢ VỀ, ĐỌC TỪ LOCAL SQL SERVER ---
    if not order_data:
        with get_db_connection() as conn:
            cursor = conn.cursor()

            # 1. Đọc thông tin lệnh từ [製造指図トラン]
            if lot_no:
                sql_ord = """
                    SELECT TOP 1 [指図番号], [製造指図No], [品目コード], [品目名M], [呼び寸法M], [材質他], [承認図番M], [指図数量], [良品数量]
                    FROM [dbo].[製造指図トラン]
                    WHERE [製造指図No] = ? AND [作成日] > DATEADD(DAY, -3600, GETDATE()) AND [削除区分] = '0'
                """
                cursor.execute(sql_ord, (lot_no,))
            else:
                sql_ord = """
                    SELECT TOP 1 [指図番号], [製造指図No], [品目コード], [品目名M], [呼び寸法M], [材質他], [承認図番M], [指図数量], [良品数量]
                    FROM [dbo].[製造指図トラン]
                    WHERE ([指図番号] = ? OR [指図番号] = ?) AND [作成日] > DATEADD(DAY, -3600, GETDATE()) AND [削除区分] = '0'
                """
                cursor.execute(sql_ord, (order_no, raw_scan))

            row = cursor.fetchone()

            if row:
                found_order_no = str(row[0]).zfill(12) if row[0] else order_no
                found_lot_no = row[1] or lot_no or raw_scan
                order_data = {
                    "source": "LOCAL_DB",
                    "order_no": found_order_no,
                    "lot_no": found_lot_no,
                    "item_code": row[2] or "",
                    "item_name": row[3] or "",
                    "size_text": row[4] or "",
                    "material_text": row[5] or "",
                    "drawing_no": row[6] or "",
                    "plan_qty": float(row[7] or 0),
                    "unit": "PC",
                    "status": "LOCAL"
                }

                # 2. Đọc bảng BOM từ bảng [dbo].[製造指図明細トラン]
                sql_bom = """
                    SELECT [BOM明細番号], [カテゴリ], [BOM品目コード], [品目名], [出庫予定数量], [出庫予定単位], [保管場所], [作業番号]
                    FROM [dbo].[製造指図明細トラン]
                    WHERE ([製造指図No] = ? OR [指図番号] = ?) AND [削除区分] = '0'
                    ORDER BY [BOM明細番号]
                """
                cursor.execute(sql_bom, (found_lot_no, found_order_no))
                for b_row in cursor.fetchall():
                    bom_list.append({
                        "pos_no": b_row[0] or "",
                        "category": b_row[1] or "",
                        "mat_code": b_row[2] or "",
                        "mat_name": b_row[3] or "",
                        "qty": abs(float(b_row[4] or 0)),
                        "unit": b_row[5] or "PC",
                        "storage_loc": b_row[6] or "",
                        "vornr": b_row[7] or ""
                    })

                # 3. Đọc quy trình Routing từ [dbo].[製造指図作業手順トラン]
                sql_rt = """
                    SELECT [作業番号], [作業区], [作業テキストキー], [作業テキスト]
                    FROM [dbo].[製造指図作業手順トラン]
                    WHERE ([製造指図No] = ? OR [指図番号] = ?) AND [削除区分] = '0'
                    ORDER BY [作業番号]
                """
                cursor.execute(sql_rt, (found_lot_no, found_order_no))
                for r_row in cursor.fetchall():
                    routing_list.append({
                        "vornr": r_row[0] or "",
                        "work_center": r_row[1] or "",
                        "kotei_code": r_row[2] or "",
                        "kotei_name": r_row[3] or ""
                    })

    if not order_data:
        raise HTTPException(
            status_code=404,
            detail=f"Mã chỉ thị [{raw_scan}] không tồn tại trên SAP hoặc CSDL!"
        )

    # Lọc danh sách tiêu hao vật tư (Consumption) theo công đoạn hiện tại (Tương tự logic Sub BOM読み込み)
    consumption_materials = []
    lot_size = order_data["plan_qty"] if order_data["plan_qty"] > 0 else 1.0

    for item in bom_list:
        mat_code = item["mat_code"].upper()
        qty = item["qty"]
        is_target = False

        # Nếu là công đoạn đóng gói (A3050, A3570) -> Chỉ tiêu hao bao bì KA*
        if kotei_code in ["A3050", "A3570"]:
            if mat_code.startswith("KA") and qty > 0:
                is_target = True
        # Công đoạn vật liệu HPP khác -> Tiêu hao bán thành phẩm/phôi thô không phải KA
        elif kotei_code.startswith("A3"):
            if not mat_code.startswith("KA") and qty > 0:
                is_target = True
        else:
            if not mat_code.startswith("KA") and qty > 0:
                is_target = True

        if is_target:
            storage = item["storage_loc"]
            if not storage:
                storage = "8931" if mat_code.startswith("KA") or "A340" in kotei_code else "8932"

            consumption_materials.append({
                "mat_code": mat_code,
                "mat_name": item["mat_name"],
                "unit": item["unit"],
                "rate": qty / lot_size,  # Tỷ lệ tiêu hao trên 1 sản phẩm
                "suggested_qty": qty,    # Số lượng đề xuất theo kế hoạch
                "lot_no": "",            # Chờ người dùng quét/nhập số Lot
                "storage_loc": storage
            })

    # Thiết bị mặc định cho công đoạn HPP
    default_machine = ""
    if kotei_code in ["A3401", "A3402"]:
        default_machine = "A931010100"
    elif kotei_code == "A3901":
        default_machine = "A932010100"
    elif kotei_code == "A3902":
        default_machine = "A932010200"

    order_data["bom"] = bom_list
    order_data["routing"] = routing_list
    order_data["consumption"] = consumption_materials
    order_data["sap_connected"] = sap_connected
    order_data["default_machine"] = default_machine

    return order_data

# 3. API: BẮT ĐẦU CÔNG ĐOẠN (F1)
@app.post("/api/report/start")
def start_work(req: StartWorkRequest):
    now = datetime.datetime.now()
    process_no = now.strftime("%y%m%d%H%M%S") # Sinh mã [工程作業処理No] 12 ký tự
    
    with get_db_connection() as conn:
        cursor = conn.cursor()
        sql = """
            INSERT INTO [dbo].[工程作業履歴トラン_SAP情報] (
                [工程作業処理No], [製造指図No], [指図番号], [工程コード],
                [担当者コード], [設備番号], [開始日時], [社内社外], [削除区分],
                [作成日], [作成者], [作成プログラムＩＤ]
            ) VALUES (?, ?, ?, ?, ?, ?, GETDATE(), '0', '0', GETDATE(), ?, 'WEB_MES')
        """
        cursor.execute(sql, (process_no, req.lot_no, req.order_no, req.kotei_code, req.emp_code, req.machine_code, req.emp_code))
        conn.commit()

    return {"success": True, "process_record_no": process_no, "start_time": now.strftime("%Y-%m-%d %H:%M:%S")}

# 4. API: HOÀN THÀNH CÔNG ĐOẠN (F2) - Ghi nhận vào các bảng Transaction
@app.post("/api/report/complete")
def complete_work(req: CompleteWorkRequest):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        conn.autocommit = False # Mở Transaction an toàn
        try:
            # A. Cập nhật bản ghi trong [工程作業履歴トラン_SAP情報]
            sql_update_history = """
                UPDATE [dbo].[工程作業履歴トラン_SAP情報]
                SET [品目コード] = ?,
                    [設備番号] = ?,
                    [完了日時] = GETDATE(),
                    [完了生産数量] = ?,
                    [不良数量] = ?,
                    [更新日] = GETDATE(),
                    [更新者] = ?,
                    [更新プログラムＩＤ] = 'WEB_MES'
                WHERE [工程作業処理No] = ? AND [削除区分] = '0'
            """
            cursor.execute(sql_update_history, (
                req.item_code, req.machine_code, req.qty_ok, req.qty_ng, req.emp_code, req.process_record_no
            ))

            # B. Lưu chi tiết lỗi nếu có phế phẩm vào [不良実績トラン]
            if req.qty_ng > 0 and req.defects:
                sql_defect = """
                    INSERT INTO [dbo].[不良実績トラン] (
                        [工程作業処理No], [不良項目名], [不良数], [削除区分], [作成日], [作成者]
                    ) VALUES (?, ?, ?, '0', GETDATE(), ?)
                """
                for df in req.defects:
                    if df.qty > 0:
                        cursor.execute(sql_defect, (req.process_record_no, df.defect_name, df.qty, req.emp_code))

            # C. Cập nhật trạng thái trong [製造指図進捗トラン]
            sql_progress = """
                UPDATE [dbo].[製造指図進捗トラン]
                SET [状態] = '完了', [更新日] = GETDATE()
                WHERE [製造指図No] = ? AND [削除区分] = '0'
            """
            cursor.execute(sql_progress, (req.lot_no,))
# Ghi nhận tiêu hao nguyên vật liệu vào [構成品目消費履歴トラン]
            if req.consume_materials:
                sql_max_no = "SELECT ISNULL(MAX(履歴No), 0) FROM [dbo].[構成品目消費履歴トラン]"
                cursor.execute(sql_max_no)
                curr_max_no = cursor.fetchone()[0]

                sql_consume = """
                    INSERT INTO [dbo].[構成品目消費履歴トラン] (
                        [履歴No], [工程作業処理No], [処理日時], [製造指図No], [品目コード],
                        [工程コード], [担当者コード], [構成品ロット番号], [構成品品目コード],
                        [消費数量], [消費数量単位], [削除区分], [作成日], [作成者], [作成プログラムID]
                    ) VALUES (?, ?, GETDATE(), ?, ?, ?, ?, ?, ?, ?, ?, '0', GETDATE(), ?, 'WEB_MES')
                """
                for c_item in req.consume_materials:
                    if c_item.qty > 0:
                        curr_max_no += 1
                        cursor.execute(sql_consume, (
                            curr_max_no, req.process_record_no, req.lot_no, req.item_code,
                            req.kotei_code, req.emp_code, c_item.lot_no or "XXX", c_item.item_code,
                            c_item.qty, c_item.unit, req.emp_code
                        ))  
            conn.commit()
            return {"success": True, "message": "Đã lưu báo cáo nhật ký sản xuất thành công!"}
        except Exception as e:
            conn.rollback()
            raise HTTPException(status_code=500, detail=f"Lỗi khi lưu CSDL: {str(e)}")

# 5. API: TRA CỨU LỊCH SỬ THAO TÁC CỦA NHÂN VIÊN (20 ngày gần nhất)
@app.get("/api/report/history/{emp_code}")
def get_user_history(emp_code: str):
    with get_db_connection() as conn:
        cursor = conn.cursor()
        sql = """
            SELECT TOP 50 
                [工程作業履歴No], [工程作業処理No], [製造指図No], [指図番号], [品目コード],
                [工程コード], [設備番号], [開始日時], [完了日時], [完了生産数量], [不良数量]
            FROM [dbo].[工程作業履歴トラン_SAP情報]
            WHERE [作成日] > DATEADD(DAY, -20, GETDATE())
              AND [担当者コード] = ?
              AND [削除区分] = '0'
            ORDER BY [工程作業履歴No] DESC
        """
        cursor.execute(sql, (emp_code,))
        rows = cursor.fetchall()
        result = []
        for r in rows:
            result.append({
                "history_no": r[0],
                "process_no": r[1],
                "lot_no": r[2],
                "order_no": r[3],
                "item_code": r[4],
                "kotei_code": r[5],
                "machine_code": r[6],
                "start_time": str(r[7]) if r[7] else "",
                "end_time": str(r[8]) if r[8] else "",
                "qty_ok": float(r[9] or 0),
                "qty_ng": float(r[10] or 0)
            })
        return result