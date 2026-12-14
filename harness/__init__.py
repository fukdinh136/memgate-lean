import sys


def utf8_stdout() -> None:
    """Cho stdout/stderr ghi UTF-8 để in được tiếng Việt khi chuyển hướng ra file trên Windows.

    Python dùng mã trang ANSI (cp1252) cho stdout khi nó là file hay pipe, nên `print` tiếng Việt chết với
    UnicodeEncodeError sau khi đo xong. Luồng không có `reconfigure` (capsys, StringIO) thì để nguyên.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")
