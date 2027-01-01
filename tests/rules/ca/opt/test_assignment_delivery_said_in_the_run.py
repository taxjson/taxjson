"""Where the run says the other reading of an option assignment's delivery
(CA-OPT-08; TJ-3223): the pass across the taxable accounts alone, one line
an underlying in its `.diag` mirrors and the account's `_wash.sum`, the
step's headline on the console and the closing block's, one `! ` line in
`tjs sum`, an `assignment-reading` advisory in the `--json` documents
(`complete` as it was). Every other file and figure is the run's without the
check; a fault of the check is one line, the books as computed; no other
reader of the `.diag` and `.sum` files takes the line; the request's flag
is the pass's own, in no help text. Made-up `.tt` books (SYQ), accounts
margin and second.
"""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _paths
from tax_rules import rule
from taxjson.rules import ids as RID
from _support.cli_inproc import inproc, inproc_let_go
from _support.suite_projects import accounts_files_project

from taxjson.engine.ca import assign_check as AC
from taxjson.lib import readiness as RD

PA, PB = "SYQ260116P00012000.TO", "SYQ260220P00012000.TO"
# TJ-3223's book (lines 4 and 6 the purchases at the strike).
BOOK = ("BUYSELL 2025-01-06 10:00:00 SYQ.TO 100 CAD 10 1000 0\n"
        f"BUYSELL 2025-11-03 10:00:00 {PA} -2 CAD 1 200 0\n"
        f"BUYSELL 2025-11-03 10:00:00 {PB} -1 CAD 3 300 0\n"
        "BUYSELL 2025-12-12 10:00:00 SYQ.TO 150 CAD 12 1800 0\n"
        "BUYSELL 2025-12-12 11:00:00 SYQ.TO -150 CAD 12.666666666666666 1900 0\n"
        "BUYSELL 2025-12-12 12:00:00 SYQ.TO 150 CAD 12 1800 0\n"
        f"ASSIGN 2025-12-12 10:30:00 {PA} 2 CAD 0 0 0\n"
        f"ASSIGN 2025-12-12 10:30:01 {PB} 1 CAD 0 0 0\n"
        "BUYSELL 2026-02-02 10:00:00 SYQ.TO -250 CAD 14 3500 0\n")
TOPIC = "assignment delivery: "
HEADLINE = "SYQ.TO in margin: 2025 gains 220.00 booked, 370.00 the other way."
# Five made-up books whose Warning, read as the statement has them, once
# offered a line to write that walks the right books wrong (the books then
# silent, the two readings agreeing): an ASSIGN line for the delivery's rows
# (4416, 5774, 6434), a warrant's size (2840), and a sized exercise said to
# be the file's own (1303). Each is right as it is; accounts m and x.
REMEDY_BOOKS = {
    "4416": {
        "m/a.tt": (
            "BUYSELL 2025-06-02 10:00:00 SYQ.TO 1500 CAD 5 7500.00 settled=2025-06-02\n"
            "BUYSELL 2025-06-03 10:00:00 SYQW.TO 50 CAD 1.5 75.00 settled=2025-06-03\n"
            "BUYSELL 2025-11-03 10:00:00 SYQ260619C00012000.TO 1 CAD 0.8 80.00 settled=2025-11-03\n"
            "BUYSELL 2025-11-10 10:00:00 SYQ260619C00012000.TO 3 CAD 0.4 120.00 settled=2025-11-10\n"
            "BUYSELL 2025-12-10 10:39:00 SYQ260619C00012000.TO -1 CAD 4 400.00 settled=2025-12-10\n"
            "ASSIGN 2025-12-10 11:17:00 SYQW.TO -50 CAD 0 0.00 exercise_of=SYQ.TO settled=2025-12-10\n"
            "BUYSELL 2025-12-10 11:17:45 SYQ.TO 25 CAD 11.5 287.50 settled=2025-12-10\n"
            "BUYSELL 2025-12-10 14:52:00 SYQ.TO -130 CAD 19.59 2546.70 settled=2025-12-10\n"
            "ASSIGN 2025-12-10 16:20:20 SYQ.TO 100 CAD 12 1200.00 settled=2025-12-10\n"
            "ASSIGN 2025-12-11 00:00:00 SYQ260619C00012000.TO -1 CAD 0 0.00 settled=2025-12-11\n"
            "BUYSELL 2025-12-11 11:27:00 SYQ260619C00012000.TO -1 CAD 4 400.00 settled=2025-12-11\n"
            "BUYSELL 2025-12-11 16:20:27 SYQ.TO 30 CAD 12 360.00 settled=2025-12-11\n"
            "BUYSELL 2025-12-11 16:20:34 SYQ.TO 70 CAD 12 840.00 settled=2025-12-11\n"
            "ASSIGN 2025-12-12 00:00:00 SYQ260619C00012000.TO -1 CAD 0 0.00 settled=2025-12-12\n"
            "BUYSELL 2025-12-15 10:20:00 SYQ.TO 50 CAD 13.37 668.50 settled=2025-12-15\n"
            "BUYSELL 2025-12-23 10:00:00 SYQ.TO -90 CAD 25.37 2283.30 settled=2025-12-23\n"),
    },
    "5774": {
        "m/a.tt": (
            "BUYSELL 2025-06-02 10:00:00 SYQ.TO 1500 CAD 5 7500.00 settled=2025-06-02\n"
            "BUYSELL 2025-11-03 10:00:00 SYQ260515P00010000.TO -1 CAD 0.6 60.00 settled=2025-11-03\n"
            "BUYSELL 2025-11-10 10:00:00 SYQ260515P00010000.TO -2 CAD 1.5 300.00 settled=2025-11-10\n"
            "BUYSELL 2025-11-17 10:00:00 SYQ260515P00010000.TO -2 CAD 0.4 80.00 settled=2025-11-17\n"
            "BUYSELL 2025-12-10 11:28:00 SYQ.TO -130 CAD 13.59 1766.70 settled=2025-12-10\n"
            "BUYSELL 2025-12-10 11:44:00 SYQ.TO -30 CAD 13.59 407.70 settled=2025-12-10\n"
            "ASSIGN 2025-12-11 16:20:00 SYQ260515P00010000.TO 3 CAD 0 0.00 settled=2025-12-11\n"
            "BUYSELL 2025-12-11 16:20:20 SYQ.TO 30 CAD 10 300.00 settled=2025-12-11\n"
            "BUYSELL 2025-12-11 16:20:27 SYQ.TO 270 CAD 10 2700.00 settled=2025-12-11\n"
            "BUYSELL 2025-12-12 13:09:00 SYQ260220C00016000.TO 1 CAD 2.2 220.00 settled=2025-12-12\n"
            "BUYSELL 2025-12-12 14:18:00 SYQ260515P00010000.TO 1 CAD 0.3 30.00 settled=2025-12-12\n"
            "ASSIGN 2025-12-12 16:20:00 SYQ260515P00010000.TO 1 CAD 0 0.00 settled=2025-12-12\n"
            "ASSIGN 2025-12-12 16:20:34 SYQ.TO 30 CAD 10 300.00 settled=2025-12-12\n"
            "ASSIGN 2025-12-12 16:20:41 SYQ.TO 70 CAD 10 700.00 settled=2025-12-12\n"
            "BUYSELL 2025-12-16 12:53:00 SYQ.TO -30 CAD 11.59 347.70 settled=2025-12-16\n"
            "BUYSELL 2025-12-24 12:46:00 SYQ.TO -90 CAD 25.37 2283.30 settled=2025-12-24\n"),
        "x/a.tt": (
            "BUYSELL 2025-06-02 10:00:01 SYQ.TO 1500 CAD 5 7500.00 settled=2025-06-02\n"
            "BUYSELL 2025-11-03 10:00:00 SYQ260220C00016000.TO 1 CAD 0.4 40.00 settled=2025-11-03\n"
            "BUYSELL 2025-11-03 10:00:00 SYQ260417C00018000.TO 1 CAD 0.6 60.00 settled=2025-11-03\n"
            "BUYSELL 2025-11-10 10:00:00 SYQ260220C00016000.TO 1 CAD 1.5 150.00 settled=2025-11-10\n"
            "BUYSELL 2025-11-10 10:00:00 SYQ260417C00018000.TO 2 CAD 0.4 80.00 settled=2025-11-10\n"
            "BUYSELL 2025-12-10 09:41:00 SYQ.TO 30 CAD 16 480.00 settled=2025-12-10\n"
            "BUYSELL 2025-12-11 13:31:00 SYQ.TO -130 CAD 17.13 2226.90 settled=2025-12-11\n"
            "ASSIGN 2025-12-11 16:20:01 SYQ260220C00016000.TO -1 CAD 0 0.00 settled=2025-12-11\n"
            "ASSIGN 2025-12-11 16:20:02 SYQ260417C00018000.TO -1 CAD 0 0.00 settled=2025-12-11\n"
            "BUYSELL 2025-12-11 16:20:48 SYQ.TO 100 CAD 16 1600.00 settled=2025-12-11\n"
            "BUYSELL 2025-12-11 16:21:16 SYQ.TO 100 CAD 18 1800.00 settled=2025-12-11\n"
            "BUYSELL 2025-12-12 00:00:00 SYQ.TO 50 CAD 16 800.00 settled=2025-12-12\n"
            "BUYSELL 2025-12-12 00:00:01 SYQ.TO 50 CAD 16 800.00 settled=2025-12-12\n"
            "BUYSELL 2025-12-12 12:41:00 SYQ260417C00018000.TO 1 CAD 0.6 60.00 settled=2025-12-12\n"
            "BUYSELL 2025-12-12 14:46:00 SYQ.TO 130 CAD 15.13 1966.90 settled=2025-12-12\n"
            "ASSIGN 2025-12-12 16:20:01 SYQ260220C00016000.TO -1 CAD 0 0.00 settled=2025-12-12\n"
            "ASSIGN 2025-12-12 16:20:02 SYQ260417C00018000.TO -2 CAD 0 0.00 settled=2025-12-12\n"
            "BUYSELL 2025-12-12 16:21:23 SYQ.TO 100 CAD 18 1800.00 settled=2025-12-12\n"
            "BUYSELL 2025-12-12 16:21:30 SYQ.TO 100 CAD 18 1800.00 settled=2025-12-12\n"
            "BUYSELL 2025-12-24 11:17:00 SYQ.TO -90 CAD 25.37 2283.30 settled=2025-12-24\n"),
    },
    "6434": {
        "m/a.tt": (
            "BUYSELL 2025-06-02 10:00:00 SYQ.TO 1500 CAD 5 7500.00 settled=2025-06-02\n"
            "BUYSELL 2025-11-03 10:00:00 SYQ260417C00010000.TO -1 CAD 2 200.00 settled=2025-11-03\n"
            "BUYSELL 2025-11-03 10:00:00 SYQ260220P00020000.TO 1 CAD 2 200.00 settled=2025-11-03\n"
            "BUYSELL 2025-11-10 10:00:00 SYQ260417C00010000.TO -2 CAD 0.6 120.00 settled=2025-11-10\n"
            "BUYSELL 2025-11-10 10:00:00 SYQ260220P00020000.TO 2 CAD 1.2 240.00 settled=2025-11-10\n"
            "BUYSELL 2025-11-17 10:00:00 SYQ260220P00020000.TO 1 CAD 0.6 60.00 settled=2025-11-17\n"
            "ASSIGN 2025-12-29 00:00:00 SYQ.TO -100 CAD 10 1000.00 settled=2025-12-29\n"
            "BUYSELL 2025-12-29 00:00:00 SYQ.TO -300 CAD 20 6000.00 settled=2025-12-29\n"
            "ASSIGN 2025-12-29 00:00:01 SYQ.TO -100 CAD 10 1000.00 settled=2025-12-29\n"
            "BUYSELL 2025-12-29 11:25:00 SYQ260417C00010000.TO -1 CAD 0.4 40.00 settled=2025-12-29\n"
            "ASSIGN 2025-12-30 00:00:00 SYQ260417C00010000.TO 2 CAD 0 0.00 settled=2025-12-30\n"
            "ASSIGN 2025-12-30 00:00:00 SYQ260220P00020000.TO -3 CAD 0 0.00 settled=2025-12-30\n"
            "BUYSELL 2025-12-30 14:20:00 SYQ.TO 130 CAD 13.59 1766.70 settled=2025-12-30\n"
            "BUYSELL 2026-01-02 10:46:00 SYQ.TO 130 CAD 15.13 1966.90 settled=2026-01-02\n"
            "BUYSELL 2026-01-02 11:25:00 SYQ.TO 70 CAD 21.13 1479.10 settled=2026-01-02\n"
            "BUYSELL 2026-01-12 12:21:00 SYQ.TO -90 CAD 25.37 2283.30 settled=2026-01-12\n"),
        "x/a.tt": (
            "BUYSELL 2025-06-02 10:00:01 SYQ.TO 1500 CAD 5 7500.00 settled=2025-06-02\n"
            "BUYSELL 2025-06-03 10:00:00 SYQW.TO 50 CAD 1.5 75.00 settled=2025-06-03\n"
            "BUYSELL 2025-11-03 10:00:00 SYQ260116P00020000.TO -2 CAD 1.2 240.00 settled=2025-11-03\n"
            "BUYSELL 2025-11-03 10:00:00 SYQ260515P00016000.TO -3 CAD 2 600.00 settled=2025-11-03\n"
            "BUYSELL 2025-11-10 10:00:00 SYQ260116P00020000.TO -1 CAD 1.2 120.00 settled=2025-11-10\n"
            "BUYSELL 2025-12-29 10:37:00 SYQ.TO 130 CAD 22.37 2908.10 settled=2025-12-29\n"
            "ASSIGN 2025-12-29 11:57:00 SYQW.TO -50 CAD 0 0.00 exercise_of=SYQ.TO settled=2025-12-29\n"
            "BUYSELL 2025-12-29 11:57:45 SYQ.TO 100 CAD 16 1600.00 settled=2025-12-29\n"
            "BUYSELL 2025-12-29 12:40:00 SYQ.TO -130 CAD 19.59 2546.70 settled=2025-12-29\n"
            "BUYSELL 2025-12-29 16:20:41 SYQ.TO 30 CAD 20 600.00 settled=2025-12-29\n"
            "BUYSELL 2025-12-29 16:20:48 SYQ.TO 270 CAD 20 5400.00 settled=2025-12-29\n"
            "ASSIGN 2025-12-29 16:20:55 SYQ.TO 100 CAD 16 1600.00 settled=2025-12-29\n"
            "ASSIGN 2025-12-30 00:00:00 SYQ260116P00020000.TO 3 CAD 0 0.00 settled=2025-12-30\n"
            "ASSIGN 2025-12-30 00:00:00 SYQ260515P00016000.TO 1 CAD 0 0.00 settled=2025-12-30\n"
            "BUYSELL 2025-12-30 11:50:00 SYQ260515P00016000.TO 1 CAD 0.3 30.00 settled=2025-12-30\n"
            "BUYSELL 2025-12-30 12:16:00 SYQ.TO 50 CAD 13.37 668.50 settled=2025-12-30\n"
            "BUYSELL 2025-12-30 14:48:00 SYQ260116P00020000.TO -1 CAD 0.4 40.00 settled=2025-12-30\n"
            "BUYSELL 2026-01-02 12:30:00 SYQ.TO -130 CAD 14.37 1868.10 settled=2026-01-02\n"
            "BUYSELL 2026-01-12 10:55:00 SYQ.TO -90 CAD 25.37 2283.30 settled=2026-01-12\n"),
    },
    "2840": {
        "m/a.tt": (
            "BUYSELL 2025-06-02 10:00:00 SYQ.TO 1500 CAD 5 7500.00 settled=2025-06-02\n"
            "BUYSELL 2025-06-03 10:00:00 SYQW.TO 50 CAD 1.5 75.00 settled=2025-06-03\n"
            "BUYSELL 2025-11-03 10:00:00 SYQ260515P00022000.TO -1 CAD 0.8 80.00 settled=2025-11-03\n"
            "BUYSELL 2025-11-03 10:00:00 SYQ260116C00012000.TO -3 CAD 2 600.00 settled=2025-11-03\n"
            "BUYSELL 2025-12-11 10:21:00 SYQ260116C00012000.TO -1 CAD 0.6 60.00 settled=2025-12-11\n"
            "ASSIGN 2025-12-11 11:47:00 SYQW.TO -50 CAD 0 0.00 exercise_of=SYQ.TO settled=2025-12-11\n"
            "ASSIGN 2025-12-11 11:47:45 SYQ.TO 100 CAD 11.5 1150.00 settled=2025-12-11\n"
            "BUYSELL 2025-12-11 14:16:00 SYQ.TO 70 CAD 20.37 1425.90 settled=2025-12-11\n"
            "BUYSELL 2025-12-11 16:20:34 SYQ.TO -200 CAD 12 2400.00 settled=2025-12-11\n"
            "ASSIGN 2025-12-12 00:00:00 SYQ260515P00022000.TO 1 CAD 0 0.00 settled=2025-12-12\n"
            "ASSIGN 2025-12-12 00:00:00 SYQ260116C00012000.TO 2 CAD 0 0.00 settled=2025-12-12\n"
            "BUYSELL 2025-12-12 00:00:00 SYQ.TO -100 CAD 12 1200.00 settled=2025-12-12\n"
            "ASSIGN 2025-12-15 00:00:00 SYQ260116C00012000.TO 1 CAD 0 0.00 settled=2025-12-15\n"
            "BUYSELL 2025-12-15 12:42:00 SYQ.TO 50 CAD 13.37 668.50 settled=2025-12-15\n"
            "BUYSELL 2025-12-24 13:22:00 SYQ.TO -90 CAD 25.37 2283.30 settled=2025-12-24\n"),
        "x/a.tt": (
            "BUYSELL 2025-06-02 10:00:01 SYQ.TO 1500 CAD 5 7500.00 settled=2025-06-02\n"
            "BUYSELL 2025-11-03 10:00:00 SYQ260619P00016000.TO -1 CAD 1.5 150.00 settled=2025-11-03\n"
            "BUYSELL 2025-11-10 10:00:00 SYQ260619P00016000.TO -3 CAD 1.5 450.00 settled=2025-11-10\n"
            "BUYSELL 2025-12-11 10:09:00 SYQ260619P00016000.TO 1 CAD 0.3 30.00 settled=2025-12-11\n"
            "BUYSELL 2025-12-11 12:12:00 SYQ.TO 30 CAD 17.59 527.70 settled=2025-12-11\n"
            "BUYSELL 2025-12-11 16:20:20 SYQ.TO 30 CAD 22 660.00 settled=2025-12-11\n"
            "BUYSELL 2025-12-11 16:20:27 SYQ.TO 70 CAD 22 1540.00 settled=2025-12-11\n"
            "BUYSELL 2025-12-11 16:20:48 SYQ.TO 200 CAD 16 3200.00 settled=2025-12-11\n"
            "ASSIGN 2025-12-12 00:00:00 SYQ260619P00016000.TO 2 CAD 0 0.00 settled=2025-12-12\n"
            "BUYSELL 2025-12-12 14:09:00 SYQ260619P00016000.TO 1 CAD 0.3 30.00 settled=2025-12-12\n"
            "BUYSELL 2025-12-24 13:13:00 SYQ.TO -90 CAD 25.37 2283.30 settled=2025-12-24\n"),
    },
    "1303": {
        "m/a.tt": (
            "BUYSELL 2025-06-02 10:00:00 SYQ.TO 1500 CAD 5 7500.00 settled=2025-06-02\n"
            "BUYSELL 2025-06-03 10:00:00 SYQW.TO 100 CAD 0.75 75.00 settled=2025-06-03\n"
            "BUYSELL 2025-11-03 10:00:00 SYQ260320C00010000.TO -4 CAD 0.6 240.00 settled=2025-11-03\n"
            "BUYSELL 2025-11-03 10:00:00 SYQ260515C00022000.TO 1 CAD 1.2 120.00 settled=2025-11-03\n"
            "BUYSELL 2025-12-29 09:33:00 SYQ.TO 70 CAD 22 1540.00 settled=2025-12-29\n"
            "ASSIGN 2025-12-29 11:07:00 SYQW.TO -100 CAD 0 0.00 0 x0.5 exercise_of=SYQ.TO settled=2025-12-29\n"
            "BUYSELL 2025-12-29 11:07:45 SYQ.TO 50 CAD 11.5 575.00 settled=2025-12-29\n"
            "ASSIGN 2025-12-29 16:20:00 SYQ260320C00010000.TO 3 CAD 0 0.00 settled=2025-12-29\n"
            "ASSIGN 2025-12-29 16:20:01 SYQ260515C00022000.TO -1 CAD 0 0.00 settled=2025-12-29\n"
            "ASSIGN 2025-12-29 16:20:20 SYQ.TO -150 CAD 10 1500.00 settled=2025-12-29\n"
            "ASSIGN 2025-12-29 16:20:27 SYQ.TO -150 CAD 10 1500.00 settled=2025-12-29\n"
            "BUYSELL 2025-12-29 16:20:34 SYQ.TO 30 CAD 22 660.00 settled=2025-12-29\n"
            "BUYSELL 2025-12-29 16:20:41 SYQ.TO 70 CAD 22 1540.00 settled=2025-12-29\n"
            "BUYSELL 2025-12-30 10:09:00 SYQ260320C00010000.TO 1 CAD 0.3 30.00 settled=2025-12-30\n"
            "BUYSELL 2025-12-30 14:46:00 SYQ.TO -70 CAD 9.59 671.30 settled=2025-12-30\n"
            "BUYSELL 2026-01-12 11:13:00 SYQ.TO -90 CAD 25.37 2283.30 settled=2026-01-12\n"),
        "x/a.tt": (
            "BUYSELL 2025-06-02 10:00:01 SYQ.TO 1500 CAD 5 7500.00 settled=2025-06-02\n"
            "BUYSELL 2025-11-03 10:00:00 SYQ260619C00022000.TO -3 CAD 0.4 120.00 settled=2025-11-03\n"
            "BUYSELL 2025-11-10 10:00:00 SYQ260619C00022000.TO -1 CAD 0.6 60.00 settled=2025-11-10\n"
            "ASSIGN 2025-12-29 00:00:00 SYQ.TO -300 CAD 22 6600.00 settled=2025-12-29\n"
            "ASSIGN 2025-12-29 16:20:02 SYQ260619C00022000.TO 3 CAD 0 0.00 settled=2025-12-29\n"
            "BUYSELL 2025-12-30 11:09:00 SYQ260619C00022000.TO 1 CAD 0.3 30.00 settled=2025-12-30\n"
            "BUYSELL 2026-01-02 11:29:00 SYQ.TO -130 CAD 17.13 2226.90 settled=2026-01-02\n"
            "BUYSELL 2026-01-12 14:28:00 SYQ.TO -90 CAD 25.37 2283.30 settled=2026-01-12\n"),
    },
}
# What a line to write would say (none is offered).
TO_WRITE = ("write", "ASSIGN line", "MULT", "ticker.map", "x<shares", "settles it",
            "add the export")


def _project(d, second=False):
    files = {"margin/a.tt": BOOK}
    accounts = {"margin": "taxable"}
    if second:
        accounts["second"] = "taxable"
        files["second/b.tt"] = "BUYSELL 2025-05-01 10:00:00 SYQ.TO 50 CAD 9 450 0\n"
    return accounts_files_project(d, accounts=accounts, files=files)


def _files(root):
    """Every file under work/ and reports/, by its path: its text."""
    return {str(p.relative_to(root)): p.read_text(errors="replace")
            for sub in ("work", "reports") for p in sorted((Path(root) / sub).rglob("*"))
            if p.is_file()}


def _without_the_line(name, text):
    """A file as the run without the check writes it: the line's lines,
    and its parser_warnings entries, removed; the run's own time of day
    (a date of the run's days with a time: a `generated_at`, in UTC or the
    local time, either side of a midnight) as NOW."""
    import datetime
    import re
    today = datetime.date.today()
    days = "|".join((today + datetime.timedelta(days=n)).isoformat() for n in (-1, 0, 1))
    text = re.sub(r"(" + days + r")[T ]\d\d:\d\d(:\d\d(\.\d+)?)?Z?", "NOW", text)
    if name.endswith(".json"):
        try:
            doc = json.loads(text)
        except ValueError:
            return text
        if isinstance(doc, dict) and isinstance(doc.get("parser_warnings"), list):
            doc["parser_warnings"] = [w for w in doc["parser_warnings"]
                                      if not str(w.get("text", "")).startswith(TOPIC)]
            if not doc["parser_warnings"]:
                # (the summary leaves out a list it has nothing for)
                del doc["parser_warnings"]
        return doc
    return [ln for ln in text.splitlines() if TOPIC not in ln]


def _err_without(text):
    """A command's stderr without its warning on the lines (the warning's
    line, its detail lines below it, and the blank line after it)."""
    out, skip = [], False
    for ln in text.split("\n"):
        if "whose option assignments give other figures read the other way" in ln:
            skip = True
            continue
        if skip and (ln.startswith("  ") or ln == ""):
            skip = ln != ""
            continue
        skip = False
        out.append(ln)
    return "\n".join(out)


@rule(RID.CA_OPT_08)
class TestTheRunSaysIt(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._td = tempfile.TemporaryDirectory()
        cls.root = _project(Path(cls._td.name) / "p")
        cls.code, cls.out, cls.err = inproc_let_go(cls.root, "run", "--no-input")

    @classmethod
    def tearDownClass(cls):
        cls._td.cleanup()

    def test_the_run_ends_as_it_did(self):
        self.assertEqual(self.code, 0, self.err[-2000:])

    def test_one_line_in_the_mirror_and_the_wash_sum(self):
        mirror = (self.root / "work" / "margin_blend.diag").read_text()
        (line,) = [ln for ln in mirror.splitlines() if TOPIC in ln]
        self.assertTrue(line.startswith(AC.LINE_HEAD + HEADLINE), line)
        # The rows of a .tt file: their places, with the account's folder (every
        # account's file may have one name), and the ASSIGN lines that settle it.
        self.assertIn("on the purchases of 150 on 2025-12-12 10:00:00 (margin/a.tt:4) and of 150 "
                      "on 2025-12-12 12:00:00 (margin/a.tt:6), by shares.", line)
        # No line to write: the statement.
        self.assertIn("by shares. Check on the broker's statement which trades delivered the "
                      "shares; no line is offered for it.", line)
        for words in TO_WRITE:
            self.assertNotIn(words, line)
        # Only the project's years: 2025's, the year-end cost; never 2026's, in
        # none of its reports.
        self.assertIn(f"{HEADLINE} Also year-end cost 2,420.00 or 2,570.00.", line)
        self.assertNotIn("2026 gains", line)
        wash = (self.root / "reports" / "margin_wash.sum").read_text()
        (said,) = [ln for ln in wash.splitlines() if TOPIC in ln]
        self.assertEqual(said, "warning: ATTENTION: " + line[len("warning: ATTENTION: [end of run] "):])
        own = (self.root / "reports" / "margin.sum").read_text()
        self.assertNotIn(TOPIC, own)

    def test_no_ticker_map_line_is_suggested(self):
        """`tjs ticker-map --suggest` reads the run's .diag files: the line
        offers none, so none is suggested (lib/ticker_map_suggest `gather`)."""
        from taxjson.lib import ticker_map_suggest as TMS
        self.assertEqual(TMS.gather(self.root), [])

    def test_the_console_and_the_run_summary(self):
        said = self.out + self.err
        self.assertIn(f"Warning: Assignment delivery: {HEADLINE}", said)
        doc = json.loads((self.root / "reports" / "run_summary.json").read_text())
        mine = [w for w in doc["parser_warnings"] if w["text"].startswith(TOPIC)]
        self.assertEqual(len(mine), 1)
        self.assertTrue(mine[0]["text"].startswith(TOPIC + HEADLINE))

    def test_sum_says_it_and_its_json_holds_the_advisory(self):
        # A person's terminal: one `! ` line; captured, the warning and its lines.
        code, text, err = inproc(self.root, "sum", env={"TAXJSON_WIDTH": "117"})
        self.assertIn("! 1 underlying whose option assignments give other figures read the "
                      "other way — tjs sum --details", text + err)
        code, text, err = inproc(self.root, "sum")
        self.assertIn("tjs sum: warning: 1 underlying whose option assignments give other "
                      f"figures read the other way\n  {HEADLINE}", err)
        code_j, doc, _ = inproc(self.root, "sum", "--json")
        r = json.loads(doc)["readiness"]
        adv = [a for a in r.get("advisories") or () if a["kind"] == "assignment-reading"]
        self.assertEqual(len(adv), 1)
        self.assertTrue(adv[0]["detail"].startswith(HEADLINE))
        self.assertEqual(adv[0]["fix"], RD.ASSIGNMENT_READING_FIX)
        self.assertFalse([i for i in r["issues"] if "assign" in json.dumps(i).lower()])

    def test_the_figures_are_the_books(self):
        code, doc, _ = inproc(self.root, "sum", "--json")
        self.assertEqual(code, 0)
        text = (self.root / "reports" / "margin_wash.sum").read_text()
        self.assertIn("220.00", text)


@rule(RID.CA_OPT_08)
class TestEverythingElseAsWithoutTheCheck(unittest.TestCase):
    """The run with the check and without it (`_say_assignment_readings`
    made a no-op): every file under work/ and reports/ the same but the
    line, and the `--json` documents the same but the advisory."""

    def _run(self, root, off, second=False):
        """The run, then the `--json` views, at ROOT (made afresh: both runs
        at one path, so a record of a path or of a file's hash is alike):
        (exit code, the files, the documents)."""
        import shutil
        shutil.rmtree(root, ignore_errors=True)
        _project(root, second=second)
        quiet = (mock.patch("taxjson.lib.pipeline._say_assignment_readings", lambda *a, **k: None)
                 if off else contextlib.nullcontext())
        with quiet:
            code = inproc_let_go(root, "run", "--no-input")[0]
            files = _files(root)
            docs = {v: inproc(root, v, "--json") for v in ("sum", "estimate", "form-export")}
        return code, files, docs

    def _strip(self, doc):
        try:
            doc = json.loads(doc)
        except ValueError:
            return doc
        r = doc.get("readiness") or {}
        if "advisories" in r:
            r["advisories"] = [a for a in r["advisories"] if a.get("kind") != "assignment-reading"]
            if not r["advisories"]:
                del r["advisories"]
        return doc

    def test_one_account_and_two(self):
        for second in (False, True):
            with self.subTest(second=second), tempfile.TemporaryDirectory() as d:
                root = Path(d) / "p"
                code_a, fa, docs_a = self._run(root, False, second)
                code_b, fb, docs_b = self._run(root, True, second)
                self.assertEqual(code_a, code_b)
                self.assertEqual(sorted(fa), sorted(fb))
                said = [n for n in fa if fa[n] != fb[n]]
                for name in said:
                    if "/.deps/" in name or name == "work/.files_written":
                        # A stage's record of its files' times and hashes, the
                        # list of all their hashes: a run's own.
                        continue
                    self.assertEqual(_without_the_line(name, fa[name]),
                                     _without_the_line(name, fb[name]), name)
                self.assertIn("reports/margin_wash.sum", said)
                for v in docs_a:
                    self.assertEqual(docs_a[v][0], docs_b[v][0], v)
                    self.assertEqual(self._strip(docs_a[v][1]), self._strip(docs_b[v][1]), v)
                    self.assertEqual(_err_without(docs_a[v][2]), docs_b[v][2], v)


@rule(RID.CA_OPT_08)
class TestWhenItRuns(unittest.TestCase):
    def test_an_accounts_own_run_says_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            root = _project(Path(d) / "p")
            code, out, err = inproc_let_go(root, "run", "--no-input", "--account", "margin")
            self.assertEqual(code, 0, err[-2000:])
            self.assertNotIn("Assignment delivery", out + err)
            for name, text in _files(root).items():
                self.assertNotIn(TOPIC, text, name)

    def test_a_fault_of_the_check_is_one_line(self):
        """The other reading's pairing raising: one line naming the fault's
        type and place, never its message; the run's end and every figure
        as without the check."""
        def broken(*a, **k):
            raise RuntimeError("a message the line never quotes 123.45")
        with tempfile.TemporaryDirectory() as d:
            root = _project(Path(d) / "p")
            with mock.patch("taxjson.engine.ca.assign_reading._swept_pairs", broken):
                code, out, err = inproc_let_go(root, "run", "--no-input")
            self.assertEqual(code, 0, err[-2000:])
            wash = (root / "reports" / "margin_wash.sum").read_text()
            (line,) = [ln for ln in wash.splitlines() if TOPIC in ln]
            self.assertTrue(line.startswith(
                "warning: ATTENTION: assignment delivery: the check of the other reading could "
                "not run, so the figures are not compared. A fault in taxjson (RuntimeError at "
                "taxjson/"), line)
            self.assertTrue(line.endswith("): please report it; the books are as computed "
                                          "(CA-OPT-08)."), line)
            self.assertNotIn("123.45", line)
            self.assertIn("220.00", wash)
            _the_summaries_say_it_could_not_run(self, root)

    def test_a_refusal_of_the_other_walk_is_one_line(self):
        """The other reading's walk refused (a ValueError): text (h), and
        `tjs sum` and `tjs estimate` say the check could not run."""
        real = AC._walk

        def walk(walker, reading, transactions, kw):
            if reading is not None:
                raise ValueError("a refusal of the walk. Its detail")
            return real(walker, reading, transactions, kw)
        with tempfile.TemporaryDirectory() as d:
            root = _project(Path(d) / "p")
            with mock.patch.object(AC, "_walk", walk):
                code, out, err = inproc_let_go(root, "run", "--no-input")
            self.assertEqual(code, 0, err[-2000:])
            wash = (root / "reports" / "margin_wash.sum").read_text()
            (line,) = [ln for ln in wash.splitlines() if TOPIC in ln]
            self.assertIn("read the other way the books cannot be built, so the figures are not "
                          "compared. A refusal of the walk.", line)
            _the_summaries_say_it_could_not_run(self, root)

    def test_the_summaries_lines_fit_in_100_columns(self):
        """Both `! ` lines of `tjs sum` / `tjs estimate` are never wrapped
        (docs/output-style.md): within 100 columns, a three-digit count too."""
        from taxjson.cli import other_readings as EST
        lines = [f"{AC.LINE_HEAD}U{i}.TO in m: 2025 gains 1.00 booked, 2.00 the other way."
                 for i in range(999)]
        lines.append(f"{AC.LINE_HEAD}the check of the other reading could not run, so the figures "
                     f"are not compared. A fault in taxjson (CA-OPT-08).")
        acts = []
        with mock.patch.object(RD, "assignment_reading_lines", lambda files: lines):
            self.assertEqual(EST._assignment_reading_check({}, False, acts, "tjs sum"), lines)
        self.assertEqual(acts, [
            "! 999 underlyings whose option assignments give other figures read the other way — "
            "tjs sum --details",
            "! the check of option assignments could not run; the books are as computed — "
            "tjs sum --details"])
        self.assertLessEqual(max(map(len, acts)), 100)

    def test_a_fault_of_taxjsons_own_class_in_the_replay_is_one_line(self):
        """An error class of taxjson's own (derived straight from Exception),
        raised by the books' code the replay walks, part-way through it: the
        same one line, the run's end and figures as without the check."""
        from taxjson.engine.ca.taxrules import CanadaTaxRules, _AssignReplay

        class _Own(Exception):
            pass
        finish = CanadaTaxRules._finish

        def broken(self, **kw):
            if isinstance(self, _AssignReplay):
                raise _Own("a message the line never quotes 123.45")
            return finish(self, **kw)
        with tempfile.TemporaryDirectory() as d:
            root = _project(Path(d) / "p")
            with mock.patch.object(CanadaTaxRules, "_finish", broken):
                code, out, err = inproc_let_go(root, "run", "--no-input")
            self.assertEqual(code, 0, err[-2000:])
            wash = (root / "reports" / "margin_wash.sum").read_text()
            (line,) = [ln for ln in wash.splitlines() if TOPIC in ln]
            self.assertTrue(line.startswith(
                "warning: ATTENTION: assignment delivery: the check of the other reading could "
                "not run, so the figures are not compared. A fault in taxjson (_Own at "
                "taxjson/engine/ca/taxrules.py:"), line)
            self.assertNotIn("123.45", line)
            self.assertIn("220.00", wash)

    def test_a_fault_of_the_books_is_not_hidden(self):
        """The same class raised by the books' own walk: no guard takes it,
        the run stops as it does without the check."""
        from taxjson.engine.ca.taxrules import CanadaTaxRules, _AssignReplay

        class _Own(Exception):
            pass
        finish = CanadaTaxRules._finish

        def broken(self, **kw):
            if not isinstance(self, _AssignReplay):
                raise _Own("the books' fault")
            return finish(self, **kw)
        with tempfile.TemporaryDirectory() as d:
            root = _project(Path(d) / "p")
            with mock.patch.object(CanadaTaxRules, "_finish", broken):
                code, out, err = inproc_let_go(root, "run", "--no-input")
            self.assertNotEqual(code, 0)
            self.assertNotIn("could not run, so the figures are not compared", out + err)
            for name, text in _files(root).items():
                self.assertNotIn(TOPIC, text, name)

    def test_the_request_flag_is_in_no_help(self):
        from taxjson.bin import taxjson_gains
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["taxjson-gains", "--help"]), \
                contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            taxjson_gains._parse_args()
        self.assertNotIn("across-accounts", out.getvalue())
        code, text, err = inproc(_paths.REPO, "--help")
        self.assertNotIn("across-accounts", text + err)
        self.assertNotIn("across-accounts", (_paths.REPO / "docs" / "commands.md").read_text())


def _the_summaries_say_it_could_not_run(case, root):
    """`tjs sum` and `tjs estimate` after a check that could not compare the
    figures: that it could not run, never that figures differ; the
    advisory's fix to report it."""
    act = "! the check of option assignments could not run; the books are as computed — tjs sum --details"
    case.assertLessEqual(len(act), 100)
    for view in (("sum",), ("estimate", "--province", "ON")):
        code, text, err = inproc(root, *view, env={"TAXJSON_WIDTH": "160"})
        case.assertIn(act, text + err, view)
        case.assertNotIn("give other figures", text + err, view)
        code, doc, _ = inproc(root, *view, "--json")
        adv = [a for a in json.loads(doc)["readiness"].get("advisories") or ()
               if a["kind"] == "assignment-reading"]
        case.assertEqual([a["fix"] for a in adv], [RD.ASSIGNMENT_NOT_RUN_FIX], view)
    case.assertEqual(RD.ASSIGNMENT_NOT_RUN_FIX,
                     "the check could not run; the books are as computed: report it")


@rule(RID.CA_OPT_08)
class TestNoLineToWrite(unittest.TestCase):
    """The five books of REMEDY_BOOKS as they are: the Warning, its figures
    and rows, and no line to write; each group sent to the statement."""

    def test_each_book_as_it_is(self):
        for name, files in REMEDY_BOOKS.items():
            with self.subTest(book=name), tempfile.TemporaryDirectory() as d:
                accounts = {a.split("/")[0]: "taxable" for a in files}
                root = accounts_files_project(Path(d) / "p", accounts=accounts, files=files,
                                              settings='province = "ON"')
                code, out, err = inproc_let_go(root, "run", "--no-input")
                self.assertEqual(code, 0, err[-2000:])
                lines = sorted({ln for a in accounts
                                for ln in (root / "work" / f"{a}_blend.diag").read_text().splitlines()
                                if TOPIC in ln})
                self.assertTrue(lines, name)
                for line in lines:
                    self.assertIn(" booked, ", line)
                    self.assertIn("Check on the broker's statement ", line)
                    self.assertIn("; no line is offered for it.", line)
                    for words in TO_WRITE:
                        self.assertNotIn(words, line)


@rule(RID.US_OPT_05)
class TestAUSProjectHasNoOtherReading(unittest.TestCase):
    """The check is Canada's (CA-OPT-08): a US project's run of the same
    book says nothing of it."""

    def test_the_same_book_in_a_us_project(self):
        book = BOOK.replace(".TO", ".US").replace(" CAD ", " USD ")
        with tempfile.TemporaryDirectory() as d:
            root = accounts_files_project(Path(d) / "p", country="usa",
                                          files={"margin/a.tt": book})
            code, out, err = inproc_let_go(root, "run", "--no-input")
            self.assertEqual(code, 0, err[-2000:])
            self.assertNotIn("Assignment delivery", out + err)
            for name, text in _files(root).items():
                self.assertNotIn(TOPIC, text, name)


@rule(RID.CA_OPT_08)
class TestNoOtherReaderTakesTheLine(unittest.TestCase):
    """Each text, in a pass's mirror and a `.sum`'s DIAGNOSTICS, reads as
    nothing to the other readers of those files; the advisory's reader takes
    it once."""

    TEXTS = (
        f"{AC.LINE_HEAD}{HEADLINE} Also 2026 gains 1,080.00 or 930.00. ASSIGN {PA} of 2025-12-12: "
        "booked, no row is its delivery by a mark, its strike or its quantity, and its premium "
        "goes to the next trade or into no gain; the other way, which takes every row at its "
        "strike from 3 days before to 7 days after, it is on the purchase of 600 on 2025-12-11. "
        "`tjs audit SYQ.TO` shows the rows (CA-OPT-08).",
        AC.cannot_walk_line("A refusal"),
        f"{AC.LINE_HEAD}the check of the other reading could not run, so the figures are not "
        "compared. A fault in taxjson (TypeError at taxjson/engine/ca/assign_check.py:1): please "
        "report it; the books are as computed (CA-OPT-08).",
    )

    def _work(self, d):
        w = Path(d)
        for a in ("margin", "second"):
            (w / f"{a}_gains_wash.json").write_text("{}")
            (w / f"{a}_gains.json.diag").write_text("")
            (w / f"{a}_blend.diag").write_text("\n".join(self.TEXTS) + "\n")
        return [w / "margin_gains_wash.json", w / "second_gains_wash.json"]

    def test_the_readiness_readers(self):
        with tempfile.TemporaryDirectory() as d:
            paths = self._work(d)
            self.assertEqual(RD.conservation_lines(paths, {"margin", "second"}), [])
            self.assertEqual(RD.stranded_advisories(paths, {"margin", "second"}), [])
            self.assertEqual(RD.unapplied_advisories(paths, {"margin", "second"}), [])
            self.assertEqual(RD.unconsumed_premium_lines(paths), [])
            self.assertEqual(RD.unsettled_compensation_lines(paths), [])
            self.assertEqual(RD.assignment_reading_lines(paths),
                             [t[len(RD.ASSIGNMENT_READING_HEAD):] for t in self.TEXTS])
            doc = RD.build(assignment_reading=RD.assignment_reading_lines(paths))
            self.assertTrue(doc["complete"])
            self.assertEqual([a["kind"] for a in doc["advisories"]], ["assignment-reading"] * 3)
            self.assertNotIn("advisories", RD.build())

    def test_the_diag_and_sum_readers(self):
        from taxjson.lib import sum_lines
        from taxjson.lib.brokerages.base import count_unbooked
        from taxjson.pipeline import diagnostics as DG
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "margin_gains_wash.json"
            out.with_name(out.name + ".diag").write_text("\n".join(self.TEXTS) + "\n")
            self.assertEqual(DG._attention_short_lines(out), [])
            self.assertEqual(DG._attention_unbacked_lines(out), [])
            self.assertEqual(DG.unbooked_lines(out), [])
            sum_text = ("DIAGNOSTICS — margin\n" + "\n".join(
                "warning: ATTENTION: " + t[len("warning: ATTENTION: [end of run] "):]
                for t in self.TEXTS) + "\n")
            self.assertIsNone(sum_lines.validation_errors(sum_text))
            self.assertEqual(sum_lines.empty_exports(sum_text), [])
            self.assertEqual(count_unbooked(sum_text.splitlines()), 0)

    def test_the_closing_blocks_short_form(self):
        from taxjson.lib import first_run as FR
        texts = [t[len("warning: ATTENTION: [end of run] "):] for t in self.TEXTS[:1]] * 1
        three = [texts[0].replace("SYQ.TO", u) for u in ("SYQ.TO", "ZZQ.TO", "QQZ.TO")]
        four = three + [texts[0].replace("SYQ.TO", "ZQQ.TO")]
        self.assertEqual(FR._assignment_items(texts, True),
                         [("Warning", f"Assignment delivery: {HEADLINE}")])
        # Three: each headline (no count line in the third's place); more: three
        # and the count.
        self.assertEqual(FR._assignment_items(three, True)[2],
                         ("Warning", "Assignment delivery: " + HEADLINE.replace("SYQ.TO", "QQZ.TO")))
        self.assertEqual(len(FR._assignment_items(three, True)), 3)
        self.assertEqual(FR._assignment_items(four, True)[2:], [
            ("Warning", "Assignment delivery: " + HEADLINE.replace("SYQ.TO", "QQZ.TO")),
            ("Warning", "Assignment delivery: 4 underlyings give other figures read the other "
                        "way, 1 more than shown")])
        self.assertEqual(len(FR._assignment_items(three, False)), 3)

    # A made-up project's closing block (three underlyings the check names and
    # four base lines: three Warnings and an Info).
    BASE_DOC = {
        "year": 2025,
        "no_purchase": [{"account": "cash", "sales": 1, "symbol": "QXT.US"},
                        {"account": "other", "sales": 1, "symbol": "ZZT.TO"}],
        "no_purchase_in_sum": [{"account": "cash", "booked": "short_cover", "sales": 1,
                                "symbol": "SHQ.TO"}],
        "zero_cost_sold": [{"account": "cash", "symbol": "QXT.US"}],
        "unchecked_accounts": [{"account": a, "positions": 1}
                               for a in ("cash", "other", "tfsa", "x")]}

    def _doc(self, n, base=True):
        import copy
        doc = copy.deepcopy(self.BASE_DOC) if base else {"year": 2025}
        text = self.TEXTS[0][len("warning: ATTENTION: [end of run] "):]
        doc["parser_warnings"] = [{"account": "margin", "text": text.replace("SYQ.TO", u)}
                                  for u in ("SYQ.TO", "ZZQ.TO", "QQZ.TO", "ZQQ.TO")[:n]]
        return doc

    def test_the_closing_block_never_folds_a_base_line(self):
        """At a terminal's widths: the base's lines as without the check; the
        check's headlines where they fit, else its one count line, else
        nothing (the console mid-run, the .diag and --details keep them)."""
        from taxjson.lib import first_run as FR

        def block(doc, w):
            """The block's entries (each its lines, wrapped at `w`)."""
            return FR.render_blocks(doc, concise=True, width_=w, details_hint=True)

        def mine(b):
            return b[0].startswith("Warning: Assignment delivery: ")
        for w in (80, 117, 160):
            with self.subTest(width=w):
                base = block(self.BASE_DOC, w)
                said = block(self._doc(3), w)
                self.assertEqual([b for b in said if not mine(b)], base)
                # (counted in text lines at the width: at 80 the base's own
                # lines wrap past the six, so none is left for the check)
                lines = sum(map(len, base[1:]))
                self.assertEqual(lines, 9 if w == 80 else 5)
                self.assertEqual([b for b in said if mine(b)], [] if w == 80 else [[
                    "Warning: Assignment delivery: 3 underlyings give other figures read the "
                    "other way — `tjs run --details`"]])
                # Room for the headlines: each of them.
                alone = block(self._doc(3, base=False), w)
                self.assertEqual(sum(map(mine, alone)), 3)
                # No room at all: the check left out.
                full = dict(self._doc(3), booked_twice=["a", "b"], income_not_held=[
                    {"account": "x", "symbol": "QQY.TO"}])
                self.assertEqual(block(full, w), block(dict(full, parser_warnings=[]), w))

    def test_the_lines_the_check_may_add(self):
        """`_assignment_fit`: given the base's (folded) lines and the budget,
        the check's lines that fold none of them."""
        from taxjson.lib import first_run as FR
        texts = [w["text"] for w in self._doc(3, base=False)["parser_warnings"]]
        heads = FR._assignment_items(texts, True)
        four = [("Info", "x")] * 4
        count = [("Warning", "Assignment delivery: 3 underlyings give other figures read the "
                             "other way — `tjs run --details`")]
        self.assertEqual(FR._assignment_fit([], texts, 6), heads)
        self.assertEqual(FR._assignment_fit(four[:2], texts, 6), heads)
        self.assertEqual(FR._assignment_fit(four[:3], texts, 6), count)
        self.assertEqual(FR._assignment_fit(four, texts, 6), count)
        self.assertEqual(FR._assignment_fit(four + [("Info", "y")], texts, 6), [])
        # One underlying: its headline or nothing (a count line is no shorter).
        self.assertEqual(FR._assignment_fit(four + [("Info", "y")], texts[:1], 6), [])
        self.assertEqual(FR._assignment_fit(four, texts[:1], 6), heads[:1])
        self.assertEqual(FR._assignment_fit(four, [], 6), [])
        self.assertEqual(FR._assignment_fit([], texts), heads)

    def test_a_headline_naming_no_account_keeps_its_underlying(self):
        """A difference whose headline names no account (a long name,
        several accounts, large figures) cut to one line keeps its
        underlying: only the check that could not run says the figures are
        not compared."""
        from taxjson.lib import first_run as FR
        bare = ("Assignment delivery: QXZ.US: 2025 gains -1,180.58 booked, -1,072.58 "
                "the other way.")
        named = ("Assignment delivery: QXZ.US in margin: 2025 gains -1,180.58 booked, "
                 "-1,072.58 the other way.")
        self.assertEqual(FR._assignment_line(bare, 80),
                         "Assignment delivery: QXZ.US: other figures read the other way")
        self.assertEqual(FR._assignment_line(named, 100),
                         "Assignment delivery: QXZ.US in margin: other figures read the other way")
        self.assertEqual(FR._assignment_line(named, 80),
                         "Assignment delivery: QXZ.US in margin: other figures read the other way")
        self.assertEqual(FR._assignment_line(named, 75),
                         "Assignment delivery: QXZ.US: other figures read the other way")
        for width in (60, 75, 80, 100, 117):
            for head in (bare, named):
                with self.subTest(width=width, head=head[21:35]):
                    line = FR._assignment_line(head, width)
                    self.assertNotIn("not compared", line or "")
        fault = (f"Assignment delivery: read the other way the books cannot be built, "
                 f"{RD.ASSIGNMENT_NOT_COMPARED}.")
        self.assertEqual(FR._assignment_line(fault, 80),
                         "Assignment delivery: the figures are not compared — `tjs run --details`")

    # The call series check's lines (engine/ca/call_reading, TJ-6246) beside
    # these: two losses, the accounts' names short or long, and its fault.
    CALLS = ("call series: 0 units denied as booked, 100 read the other way: "
             "ZZR.TO loss of 2025-02-10 (margin).",
             "call series: 0 units denied as booked, 100 read the other way: "
             "ZZR.TO loss of 2025-02-11 (cash).")
    FAULT = ('call series: the check for another reading of your call series could not run '
             '(TypeError: "a made-up fault of the check, long enough to pass any width of a '
             'terminal at all").')

    def _both(self, free, n_assign=3, accounts=("margin", "cash"), fault=False):
        """A document whose base lines (Warnings, which never fold) leave
        `free` of the closing block's slots, with both checks' lines."""
        base = [{"account": "m", "text": f"made-up topic {i}: a parser's warning"}
                for i in range(5 - free)]
        calls = [{"account": a, "text": t.replace("(margin)", f"({accounts[0]})").replace(
            "(cash)", f"({accounts[1]})")} for a, t in zip(accounts, self.CALLS)]
        if fault:
            calls = [{"account": accounts[0], "text": self.FAULT}]
        return {"year": 2025, "parser_warnings": base + calls + self._doc(
            n_assign, base=False)["parser_warnings"]}, {"year": 2025, "parser_warnings": base}

    def test_both_checks_in_the_room_the_base_leaves(self):
        """The two checks' lines after the base's, together in the text
        lines it leaves at the width (lib/first_run `_checks_fit`; the
        closing line wraps at 80): the call series' line first, then this
        check's (its headlines, else its count line, else none); each one
        line at the width; the base's lines as without them; the block
        within its six lines."""
        from taxjson.lib import first_run as FR

        def block(doc, w):
            return FR.render_blocks(doc, concise=True, width_=w, details_hint=True)

        def theirs(b):
            return "Call series: " in b[0]

        def mine(b):
            return b[0].startswith("Warning: Assignment delivery: ")
        long_names = ("a-taxable-account-with-a-long-name-1", "a-taxable-account-with-a-long-name-2")
        for w in (80, 117, 160):
            for free in (0, 1, 2, 3, 4):
                for accounts, fault in ((("margin", "cash"), False), (long_names, False),
                                        (long_names, True)):
                    with self.subTest(width=w, free=free, accounts=accounts[0], fault=fault):
                        doc, without = self._both(free, accounts=accounts, fault=fault)
                        said = block(doc, w)
                        base = block(without, w)
                        checks = [b for b in said if theirs(b) or mine(b)]
                        self.assertEqual([b for b in said if b not in checks], base)
                        # after the base's lines, before the closing line
                        self.assertEqual(said[len(base) - 1:-1], checks)
                        self.assertLessEqual(len(said) - 1, FR.CONCISE_BUDGET)
                        for b in checks:
                            self.assertEqual(len(b), 1, b)
                            self.assertLessEqual(len(b[0]), w, b)
                        # the text lines free: the closing line takes two at 80
                        lines = free - (len(base[-1]) - 1)
                        self.assertEqual(len(base[-1]), 2 if w < 100 else 1)
                        self.assertLessEqual(sum(map(len, said[1:])),
                                             max(FR.CONCISE_BUDGET, sum(map(len, base[1:]))))
                        if checks:
                            self.assertLessEqual(sum(map(len, said[1:])), FR.CONCISE_BUDGET)
                        self.assertEqual(sum(map(theirs, checks)), min(max(lines, 0), 1))
                        self.assertEqual(sum(map(mine, checks)),
                                         0 if lines < 2 else 1 if lines < 4 else 3)
        # Named while they fit, else counted, else left off; the fault's detail goes.
        doc = self._both(4, accounts=long_names)[0]
        self.assertIn("[a-taxable-account-with-a-long-name-1, a-taxable-account-with-a-long-name-2] "
                      "Call series: ", block(doc, 160)[-5][0])
        self.assertEqual(block(doc, 117)[-5], ["Warning: [2 accounts] Call series: 2 superficial "
                                               "losses read another way — `tjs sum --details`"])
        self.assertEqual(block(doc, 80)[-3], ["Warning: [2 accounts] Call series: 2 superficial "
                                              "losses read another way"])
        self.assertEqual(block(self._both(4, accounts=long_names, fault=True)[0], 80)[-3],
                         ["Warning: Call series: the check could not run"])

    def test_the_lines_both_checks_may_add(self):
        """`_checks_fit`: given the base's (folded) lines, the width and the
        budget, both checks' lines that fold none of them."""
        from taxjson.lib import first_run as FR
        texts = [w["text"] for w in self._doc(2, base=False)["parser_warnings"]]
        call = [("Warning", "[margin, cash] Call series: 2 superficial losses read another way — "
                            "`tjs sum --details`")]
        heads = FR._assignment_items(texts, True)
        # `used`: the text lines of the base's entries and the closing line
        self.assertEqual(FR._checks_fit(1, call, texts), call + heads)
        self.assertEqual(FR._checks_fit(3, call, texts), call + heads)
        self.assertEqual(FR._checks_fit(4, call, texts), call + [(
            "Warning", "Assignment delivery: 2 underlyings give other figures read the other way — "
                       "`tjs run --details`")])
        self.assertEqual(FR._checks_fit(5, call, texts), call)
        self.assertEqual(FR._checks_fit(6, call, texts), [])
        self.assertEqual(FR._checks_fit(7, call, texts), [])
        self.assertEqual(FR._checks_fit(5, [], texts, 80), [(
            "Warning", "Assignment delivery: 2 underlyings give other figures")])
        self.assertEqual(FR._checks_fit(1, call, [], 50), [])
        # a base entry that wraps takes the line a check would have had
        doc = self._both(2, n_assign=2)[0]
        doc["parser_warnings"][0]["text"] = "made-up topic 0: " + "a long parser warning " * 5
        said = FR.render_blocks(doc, concise=True, width_=117, details_hint=True)
        self.assertEqual([len(b) for b in said[1:]], [2, 1, 1, 1, 1])
        self.assertIn("Call series: ", said[-2][0])


@rule(RID.CA_OPT_08)
class TestTheBooksWalkLoadsNoCheck(unittest.TestCase):
    """A books' walk alone, in a process of its own, never loads the other
    reading's modules: they are imported by the check alone."""

    CODE = (
        "import contextlib, io, sys\n"
        "sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2])\n"
        "import taxjson\n"
        "assert taxjson.__file__.startswith(sys.argv[1]), taxjson.__file__\n"
        "from _support.engine_years import _tt\n"
        "from taxjson.engine.ca.taxrules import CanadaTaxRules\n"
        "rows = _tt(sys.stdin.read(), account='m')\n"
        "with contextlib.redirect_stderr(io.StringIO()):\n"
        "    res = CanadaTaxRules().compute_gains(rows)\n"
        "assert res['transactions']\n"
        "print(sorted(m for m in sys.modules if m.startswith('taxjson.engine.ca.assign_')))\n")

    def test_the_books_walk_alone(self):
        book = "\n".join(" ".join(ln.split()[:8]) for ln in BOOK.splitlines())
        r = subprocess.run([sys.executable, "-P", "-B", "-c", self.CODE, str(_paths.SRC),
                            str(_paths.TESTS)], input=book, capture_output=True, text=True,
                           timeout=300)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertEqual(r.stdout.strip(), "[]")


if __name__ == "__main__":
    unittest.main()
