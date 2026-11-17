class BusinessError(Exception):
    """Lỗi nghiệp vụ có thông báo tiếng Việt hiện thẳng cho người dùng."""

    def __init__(self, code: str, message: str, status: int = 400, field: str = ""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        # Tên ô trong form bị sai (vd "monthly_fee"): giao diện báo lỗi ngay dưới ô đó. Trống = lỗi chung.
        self.field = field
