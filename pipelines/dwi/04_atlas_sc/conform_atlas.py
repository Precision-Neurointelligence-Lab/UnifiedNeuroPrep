#!/usr/bin/env python
"""Prepare an atlas exactly as QSIRecon 1.2.0 does before registering it (interfaces/utils.py: ConformAtlas):
validate the qform/sform and reorient the image to LPS. Calls QSIRecon's own interface, so the result is identical.
Run inside the QSIRecon container.
Usage: conform_atlas.py <atlas.nii[.gz]> <out.nii.gz>
"""
import os
import shutil
import sys
import tempfile

from qsirecon.interfaces.utils import ConformAtlas

src, out = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
work = tempfile.mkdtemp(prefix="conform_", dir=os.path.dirname(out))
os.chdir(work)
res = ConformAtlas(in_file=src, orientation="LPS").run()
shutil.copyfile(res.outputs.out_file, out)
os.chdir(os.path.dirname(out))
shutil.rmtree(work, ignore_errors=True)
