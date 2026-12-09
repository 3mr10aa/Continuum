"""python3 -m readers <scene.ma> [--json out.json]"""
import sys

from . import maya_ma

raise SystemExit(maya_ma.main(sys.argv[1:]))
