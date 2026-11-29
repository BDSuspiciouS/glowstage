import os

# numpy's OpenBLAS sets aside a work buffer for every processor core the moment it loads: about
# 30 MB a core, close to half a gigabyte of memory Windows keeps for Glowstage on a 16-core PC,
# for matrix sums that are tiny here (a 3x3 color matrix, a mel filter bank, chord templates).
# One thread does them just as fast (tools/show_bench.py takes the same 4.1 s on a song either
# way) and Glowstage holds about 480 MB less. This runs before anything imports numpy, since every
# way in (Glowstage.pyw, the built exe, python -m glowstage) imports this package first. A value
# that is already set stays.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
