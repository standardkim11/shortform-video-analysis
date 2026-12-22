class AppError(Exception):
    """A safe, user-facing message. Never include keys or raw HTTP URLs."""


class InvalidModelOutput(AppError):
    """Pass final answer text to report storage, never into the error message."""
    def __init__(self, message, final_text, model):
        super().__init__(message)
        self.final_text = final_text
        self.model = model


