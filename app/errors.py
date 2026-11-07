class BusinessError(Exception):
    """Lỗi nghiệp vụ có thông báo tiếng Việt hiện thẳng cho người dùng."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
