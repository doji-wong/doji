#!/bin/sh
# Checks the Mac app's decisions (mac/tests). Needs only Apple's command line tools.
cd "$(dirname "$0")" || exit 1
made=$(mktemp -d)
swiftc -swift-version 5 -o "${made:?}/tests" Sources/Rules.swift tests/main.swift && "$made/tests" ../qml/i18n/en.json Sources/*.swift
result=$?
rm -f "${made:?}/tests"; rmdir "$made"
exit $result
