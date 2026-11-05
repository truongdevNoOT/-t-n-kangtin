from pydantic import BaseModel
from typing import Optional, List

class LoginRequest(BaseModel):
    emp_code: str

class StartWorkRequest(BaseModel):
    order_no: str
    lot_no: str
    kotei_code: str
    emp_code: str
    machine_code: Optional[str] = ""

class DefectItem(BaseModel):
    defect_name: str
    qty: float

# Cập nhật trong models.py:
class ConsumeItemDto(BaseModel):
    item_code: str
    lot_no: str
    storage_loc: str
    qty: float
    unit: str
    
class CompleteWorkRequest(BaseModel):
    process_record_no: str     # 工程作業処理No
    order_no: str              # 指図番号
    lot_no: str                # 製造指図No
    item_code: str             # 品目コード
    kotei_code: str            # 工程コード
    emp_code: str              # 担当者コード
    machine_code: str          # 設備番号
    qty_ok: float              # 完了生産数量
    qty_ng: float              # 不良数量
    work_time_min: float       # 実際作業時間 (phút)
    defects: Optional[List[DefectItem]] = []
    consume_materials: Optional[List[ConsumeItemDto]] = []  # <--- Bổ sung tiêu hao vật tư

