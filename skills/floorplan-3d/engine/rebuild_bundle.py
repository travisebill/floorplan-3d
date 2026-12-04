#!/usr/bin/env python3
"""Rebuild viewer/app.js from viewer/src after editing the viewer. Needs Node.js.

Usage: rebuild_bundle.py NODE_MODULES_DIR

NODE_MODULES_DIR must contain three and esbuild (for example `npm i three esbuild` in a scratch
directory). The normal build does not need this: build_html.py uses the app.js that ships here.
"""
import os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
entry = os.path.join(HERE, "viewer", "src", "main.js")
out = os.path.join(HERE, "viewer", "app.js")


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    modules = os.path.abspath(sys.argv[1])
    esbuild = os.path.join(modules, ".bin", "esbuild")
    if not os.path.exists(esbuild):
        raise SystemExit("no esbuild in " + modules)
    env = dict(os.environ, NODE_PATH=modules)
    subprocess.run([esbuild, entry, "--bundle", "--minify", "--format=iife", "--target=es2020", "--outfile=" + out],
                   check=True, env=env)
    print(out, os.path.getsize(out), "bytes")


if __name__ == "__main__":
    main()
