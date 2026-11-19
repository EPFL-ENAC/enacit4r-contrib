"""Data contribution pipeline: intake, validation, submission."""

from enacit4r_contrib.issues import Issue, Report

Bundle = dict[str, bytes]
"""A contribution: relative POSIX path -> file content."""

__all__ = ["Bundle", "Issue", "Report"]
