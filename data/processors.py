import ast


def _unparse_signature(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    # best-effort readable signature without executing code
    args = []
    for a in fn.args.args:
        args.append(a.arg)
    if fn.args.vararg:
        args.append("*" + fn.args.vararg.arg)
    for a in fn.args.kwonlyargs:
        args.append(a.arg)
    if fn.args.kwarg:
        args.append("**" + fn.args.kwarg.arg)
    return f"{fn.name}({', '.join(args)})"

def _get_docstring(node: ast.AST) -> str:
    doc = ast.get_docstring(node, clean=True)
    return doc or ""