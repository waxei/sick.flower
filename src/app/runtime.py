import threading


def configure_parser_thread_stack(size: int = 16 * 1024 * 1024) -> None:
    """Give worker threads enough stack for the recursive JSON parser.

    CPython's json module is recursive; on musl-based Alpine the default thread
    stack is small enough that a deeply nested document can crash the process
    with SIGSEGV before RecursionError is raised. A line-level nesting check is
    the primary defence, this is the second one.
    """

    try:
        threading.stack_size(size)
    except (ValueError, RuntimeError):
        # Some platforms do not allow changing the stack size; the parser
        # pre-check still protects the process.
        pass
