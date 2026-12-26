from cyan.colors import OK


class LeavingCM:
    def __enter__(self) -> "LeavingCM":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> bool:
        print(f"{OK} Cleaning up temporary directory...")
        return False  # Do not suppress exceptions
