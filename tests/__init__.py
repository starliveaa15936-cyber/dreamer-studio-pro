# -*- coding: utf-8 -*-
import os
import tempfile

# Running some of the files alone must not open, or write to, the real settings and last session.
os.environ.setdefault("DREAMER_CONFIG_DIR", tempfile.mkdtemp(prefix="dreamer_test_"))
os.environ.setdefault("DREAMER_LOG_DIR", os.environ["DREAMER_CONFIG_DIR"])
