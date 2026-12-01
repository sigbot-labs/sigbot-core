"""Capabilities for reviewed embedded strategies; not an OS security sandbox."""

import __future__
import builtins
import datetime
import decimal
import json
import math
import operator
import statistics
import sys
import time
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace

from RestrictedPython import compile_restricted
from RestrictedPython.Guards import (
    full_write_guard,
    guarded_iter_unpack_sequence,
    guarded_unpack_sequence,
    safe_builtins,
    safer_getattr,
)


class EmbeddedStrategyPolicy:
    @staticmethod
    def attribute(value, name, *default):
        if (
            value is datetime.datetime
            or value is datetime.date
            or isinstance(value, (datetime.datetime, datetime.date))
        ) and name in {"now", "utcnow", "today"}:
            raise PermissionError("use the supplied ctx.clock instead of wall time")
        return safer_getattr(value, name, *default)

    @staticmethod
    def write(value):
        if type(value).__module__ == "sigbot_strategy":
            return value
        return full_write_guard(value)

    @classmethod
    def modules(cls, sdk):
        return {
            "__future__": SimpleNamespace(annotations=__future__.annotations),
            "sigbot_sdk": SimpleNamespace(Effects=sdk.Effects),
            "math": math,
            "json": SimpleNamespace(dumps=json.dumps, loads=json.loads),
            "decimal": SimpleNamespace(
                Decimal=decimal.Decimal, localcontext=decimal.localcontext
            ),
            "datetime": SimpleNamespace(
                datetime=datetime.datetime,
                date=datetime.date,
                timedelta=datetime.timedelta,
                timezone=datetime.timezone,
            ),
            "statistics": SimpleNamespace(
                **{
                    name: getattr(statistics, name)
                    for name in (
                        "mean",
                        "fmean",
                        "median",
                        "median_low",
                        "median_high",
                        "mode",
                        "multimode",
                        "stdev",
                        "pstdev",
                        "variance",
                        "pvariance",
                        "quantiles",
                        "geometric_mean",
                        "harmonic_mean",
                    )
                }
            ),
        }

    @staticmethod
    def inplace(operation, left, right):
        operations = {
            "+=": operator.iadd,
            "-=": operator.isub,
            "*=": operator.imul,
            "/=": operator.itruediv,
            "//=": operator.ifloordiv,
            "%=": operator.imod,
            "**=": operator.ipow,
            "<<=": operator.ilshift,
            ">>=": operator.irshift,
            "&=": operator.iand,
            "^=": operator.ixor,
            "|=": operator.ior,
        }
        return operations[operation](left, right)

    @classmethod
    def namespace(cls, sdk, output):
        modules = cls.modules(sdk)

        def import_module(name, globals=None, locals=None, fromlist=(), level=0):
            fromlist = fromlist or ()
            if level or name not in modules or "*" in fromlist:
                raise ImportError(
                    f"strategy import {name!r} is not allowed; add external sources to Datafeed"
                )
            module = modules[name]
            for attribute in fromlist:
                cls.attribute(module, attribute)
            return module

        class Printer:
            def __init__(self, getter=None):
                pass

            def _call_print(self, *values, **options):
                if options.pop("file", None) is not None:
                    raise PermissionError("strategy print destinations are host-owned")
                builtins.print(*values, **options, file=output)

            def __call__(self):
                return output.value

        allowed = dict(safe_builtins)
        allowed.update(
            {
                name: getattr(builtins, name)
                for name in (
                    "dict",
                    "list",
                    "set",
                    "frozenset",
                    "tuple",
                    "enumerate",
                    "iter",
                    "next",
                    "sum",
                    "min",
                    "max",
                    "all",
                    "any",
                    "sorted",
                    "reversed",
                )
            }
        )
        allowed.update(__import__=import_module, getattr=cls.attribute)
        return {
            "__name__": "sigbot_strategy",
            "__metaclass__": type,
            "__builtins__": allowed,
            "_getattr_": cls.attribute,
            "_getitem_": operator.getitem,
            "_getiter_": iter,
            "_write_": cls.write,
            "_iter_unpack_sequence_": guarded_iter_unpack_sequence,
            "_unpack_sequence_": guarded_unpack_sequence,
            "_inplacevar_": cls.inplace,
            "_print_": Printer,
        }

    @classmethod
    def execute(
        cls, code, class_name, method, serialized_context, serialized_input, sdk
    ):
        stdout, stderr = sdk.BoundedOutput(), sdk.BoundedOutput()
        previous_trace = sys.gettrace()
        deadline = time.monotonic() + 5
        remaining = 1_000_000

        def trace(frame, event, argument):
            nonlocal remaining
            if frame.f_code.co_filename == "strategy.py":
                frame.f_trace_opcodes = True
                remaining -= 1
                if remaining <= 0 or time.monotonic() >= deadline:
                    raise TimeoutError("strategy Python execution budget exceeded")
            return trace

        with redirect_stdout(stdout), redirect_stderr(stderr), decimal.localcontext():
            try:
                namespace = cls.namespace(sdk, stdout)
                compiled = compile_restricted(code, "strategy.py", "exec")
                sys.settrace(trace)
                exec(compiled, namespace, namespace)
                strategy = namespace[class_name]()
                context = sdk.Context(serialized_context)
                value = sdk.Input.from_json(serialized_input)
                effects = getattr(strategy, method)(context, value)
                result = json.loads(context.finish(effects))
            except BaseException as error:
                result = {"error": f"{type(error).__name__}: {error}"}
            finally:
                sys.settrace(previous_trace)
        result.update(stdout=stdout.value, stderr=stderr.value)
        return json.dumps(result, allow_nan=False)
