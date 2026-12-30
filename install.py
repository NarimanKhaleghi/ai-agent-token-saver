#!/usr/bin/env python3
"""Convenience entry point: python3 install.py --profile conservative --yes"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tokensaver.cli import main
if __name__ == "__main__":
    sys.exit(main(["install"] + sys.argv[1:]))
