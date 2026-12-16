#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Install Pardus GP Client together with the GlobalProtect client it drives.
# apt installs both packages from this folder (GlobalProtect first, as pardus-gp depends on it)
# and pulls the Debian packages they need. Nothing is downloaded from PyPI.
set -e

cd "$(dirname "$0")"
exec sudo apt install ./GlobalProtect_deb-*.deb ./pardus-gp_*.deb
