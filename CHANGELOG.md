# Changelog

## 0.8.1

- `GitHubRepo.commit_tree` sends each text file inside the tree request, in
  requests of 2 MiB at most. Before, each file was one request, and GitHub
  refused a submission of more than about 80 files for 60 seconds
  (`SecondaryRateLimitExceeded`). A submission of 293 text files now needs 1
  tree request, not 293 blob requests. A binary file is still one blob
  request; these now go one at a time.

## 0.8.0

The intake keeps the files on disk. The memory of a request no longer
grows with the size of the upload.

Changes that can break your code:

- The router gives the validator and the sink a `FileBundle`, not a
  `dict`. It is a read-only mapping: `bundle[path]`, `path in bundle`,
  `for path in bundle` and `bundle.items()` work. `bundle | other`,
  `bundle.copy()` and `bundle[path] = data` do not. Read one file at a
  time: `sorted(bundle.items())` reads every file at once.
- `Bundle` is now `Mapping[str, bytes]`, not `dict[str, bytes]`.
- New default limits: `max_file_bytes` is 1 GiB (was 50 MiB) and
  `max_total_bytes` is 2 GiB (was 200 MiB). Give the old values to
  `contribution_router` to keep them. Raise the body limit of your
  ingress to match.
- `max_files` is 5000 (was 500). One test can have many photos and
  curves.

New:

- `contribution_router(tmpdir=...)`: the folder for the files of each
  request. The default is the TMPDIR of the system.
- `read_upload(..., dir=...)` writes the files to `dir` and returns a
  `FileBundle`. Each item can be bytes or a binary file.
- `LfsStore.store` takes a `Path` as a value and streams that file. It
  sends at most 20 objects per batch request, with fresh credentials for
  each.
- A zip entry that is a symbolic link is skipped, as in a tar.
