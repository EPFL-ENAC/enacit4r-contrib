# HTTP API

`contribution_router` adds two endpoints to your backend. The browser
uses the first endpoint to check the files while the contributor
corrects them. It uses the second endpoint to submit them. With an
`identity`, a third endpoint edits an open contribution. This page
gives the request format, each status code, the limits, and a browser
client.

## The endpoints

| Endpoint              | Purpose                                     |
| --------------------- | ------------------------------------------- |
| `POST /validate`      | Check the files. Nothing is stored.         |
| `POST /contributions` | Check the files again, then submit them.    |
| `PUT /contributions/{number}` | Edit an open contribution. Only with `identity`, and a sink with `update`. |
| `GET /contributions/{id}/state` | The state of a draft. Only with `public_state`. |
| `GET /contributions/jobs/{job}` | The state of a submission, then its result. Only with `background=True`. |

The two endpoints take `multipart/form-data`. Each file is one part in
the field `files`. The file name of the part is the relative path of
the file, for example `my-walls/02_fd_curve/fd_curve_A1.csv`. A part
can also be a `.zip` or a `.tar.gz` archive. The intake expands it.

`POST /contributions` also takes these text fields:

| Field         | Rule                                       |
| ------------- | ------------------------------------------ |
| `name`        | Required, one line, 1 to 200 characters    |
| `email`       | Required, a valid email address            |
| `institution` | Required, one line, 1 to 200 characters    |
| `orcid`       | Optional, for example `0000-0002-1825-0097` |
| `note`        | Optional, up to 2000 characters            |

An empty optional field is the same as no field. With
`contributor=Model`, the router reads the fields of your model instead.

The browser can also send one field `contributor` with a JSON object,
for example `{"name": "Ada", "email": "ada@example.org"}`. Then the
router ignores the other contributor fields. JSON that is not valid
answers 422.

The state route answers 200 with `{"id": ..., "state": ...}`, or 404.
It returns no contributor data.

## Who submits

The library has no sign-in. Your project knows who sends the request,
and gives it with the argument `identity`: a FastAPI dependency that
returns a `Person`, or None for a visitor.

```python
from fastapi import Depends

from enacit4r_contrib import Person, contribution_router


async def identity(user=Depends(my_sign_in)) -> Person | None:
    if user is None:
        return None
    return Person(user.id, user.name, user.verified_email, curator=user.is_curator)


app.include_router(contribution_router(pipeline, allow=["*.csv"], identity=identity))
```

| Field          | Meaning                                                    |
| -------------- | ---------------------------------------------------------- |
| `id`           | The stable id of the account in your project, for example a random id. It is public, so it cannot be an address: a value with `@` or a space raises `ValueError` |
| `name`         | The name                                                   |
| `email`        | An address that your project verified                      |
| `other_emails` | Other verified addresses, only to find the owner of an old contribution |
| `contributor`  | The person can send a contribution. True by default        |
| `curator`      | The person reviews. False by default                       |
| `fields`       | Other verified values of the form, for example `{"institution": "EPFL"}` |

With an `identity`:

- A visitor gets 401 on `POST /contributions`, and a `Person` without
  `contributor` gets 403. `POST /validate` stays open to each visitor.
- The name, the address and the `fields` of the person replace the same
  fields of the form or of the JSON field `contributor`. A blank value
  keeps the value of the form.
- The sink writes `Person.id` in the trailer `Submitter-id` of the
  commit. It says who owns the contribution.
- A person can have 5 open contributions. Change it with
  `Pipeline(..., max_open_per_person=5)`. It does not count for a
  curator.
- A custom sink must accept `person` in `submit` and `person_id` in
  `open_count`. Read [Sinks](sinks.md#write-a-different-sink).
- The router adds `PUT /contributions/{number}`, the edit, if the sink
  has an `update` (`PullRequestSink` has one, `DraftSink` does not).

Without `identity`, each visitor can send a contribution, as in 0.9.0.

## Status codes

The body of an answer has one of two shapes. A report is
`{"valid": bool, "issues": [Issue, ...]}`. An error is
`{"detail": ...}`.

| Endpoint              | Status | Body                         | Cause                                      |
| --------------------- | ------ | ---------------------------- | ------------------------------------------ |
| `POST /validate`      | 200    | Report                       | The check ran. Read `valid`.               |
| `POST /validate`      | 400    | `{"detail": str}`            | The upload is refused, for example a bad path or a large file |
| `POST /validate`      | 503    | `{"detail": str}`            | The validator raised an exception          |
| `POST /contributions` | 201    | Report, with `id` and `url`  | The review request is open                 |
| `POST /contributions` | 202    | `{"job": str, "state": "queued"}` | The job is accepted. Only with `background=True`. |
| `POST /contributions` | 400    | `{"detail": str}`            | The upload is refused                      |
| `POST /contributions` | 401    | `{"detail": str}`            | No sign-in. Only with `identity`           |
| `POST /contributions` | 403    | `{"detail": str}`            | The `Person` is not a `contributor`        |
| `POST /contributions` | 422    | Report                       | The data has one or more errors, or the sink refused the files (`Refused`) |
| `POST /contributions` | 422    | `{"detail": [error, ...]}`   | A contributor field is not valid           |
| `POST /contributions` | 429    | `{"detail": str}`            | The rate limit, the review-queue limit, the limit for one person, or `max_waiting` with `background=True` |
| `POST /contributions` | 502    | `{"detail": str}`            | The sink failed. Nothing is submitted.     |
| `POST /contributions` | 503    | `{"detail": str}`            | The router has `enabled=False`             |

In a 422 answer, `issues` tells you that the data has errors. A
`detail` tells you that a contributor field has an error.

The answers of `PUT /contributions/{number}` are in
[Edit a contribution](#edit-a-contribution).

The sink can refuse the files after the validator, for example an id
that a contribution that waits for review already has, or a protected
path. The answer is then 422 with the issues of the sink, and nothing
is written. In 0.9.0, a duplicate id that only the sink saw gave 502.

## Edit a contribution

`PUT /contributions/{number}` adds one commit to an open contribution.
The owner of the contribution (with `contributor`) or a curator can
call it. The route exists only with an `identity` and a sink that has
an `update`. Read [Sinks](sinks.md#edit-an-open-contribution) for what
the sink does.

The route takes `multipart/form-data`, with no contributor field:

| Field      | Rule                                                         |
| ---------- | ------------------------------------------------------------ |
| `files`    | The files that changed, and each table again, the same as in `POST`. One file at least |
| `head_sha` | Required. The `head_sha` of `GET /contributions/{number}`, or of the answer of the last edit |
| `keep`     | Optional. A JSON object: a path in the upload, then a path in the pull request, for each file that stays |

- The route does not remove a top folder. Give each path as `allow`
  knows it, in `files` and in `keep`. A folder of files that worked
  with `POST` can thus get 422 here.
- Each left path of `keep` follows the rules of a sent file: `allow`,
  `skip` and a safe path. Else the answer is 422.
- A file that is not in `files` and not in `keep` leaves the pull
  request. Thus send back each path that the read route gave, also the
  web versions of a photo.
- The router checks the full bundle, with the kept files: the issues of
  the intake, then `Pipeline.check`.

| Status | Body                                        | Cause                                      |
| ------ | ------------------------------------------- | ------------------------------------------ |
| 200    | Report, with `id`, `url`, `number` and `head_sha` | The commit is on the branch          |
| 202    | `{"job": str, "state": "queued"}`           | The job is accepted. Only with `background=True` |
| 400    | `{"detail": str}`                           | The upload is refused                      |
| 401    | `{"detail": str}`                           | No sign-in                                 |
| 403    | `{"detail": str}`                           | Not the owner and not a curator, or not a `contributor` |
| 404    | `{"detail": str}`                           | Not an open contribution: closed, from a fork, or not made by the library |
| 409    | `{"detail": str, "reason": str, "head_sha": str}` | The branch moved since `head_sha`    |
| 422    | Report                                      | The data has errors, or the sink refused the files |
| 422    | `{"detail": str}`                           | `head_sha` is missing, or `keep` is not valid |
| 429    | `{"detail": str}`                           | The rate limit, the same counter as `POST` |
| 502    | `{"detail": str}`                           | The git host or the LFS server failed. Nothing changed |
| 503    | `{"detail": str}`                           | The router has `enabled=False`             |

After a 409, `head_sha` is the head of the branch now. `reason` tells
why the branch moved:

- `refreshed`: each commit since your `head_sha` is a
  [refresh](refresh.md). The rows of the person did not change. Keep
  what the person typed, take the new `head_sha`, and send again with
  no question.
- `edited`: someone changed the contribution. Tell the person, and load
  the contribution again.

Keep the `head_sha` of a 200 answer for the next edit.

## Submit in the background

Use `background=True` when a proxy cuts a request before a submission
can end. A submission runs the validator, uploads the files and opens
the review request. This can take more than one minute.

```python
contribution_router(pipeline, allow=["*.csv"], background=True)
```

With `background=True`, `POST /contributions` does the intake in the
request: the contributor fields, the paths and the limits. A refused
upload gets the same answer as before (400, 422, 429 or 503). When the
upload passes the intake, the answer is
`202 {"job": "<id>", "state": "queued"}`. A task in the same process
then does the submission.

The browser polls `GET /contributions/jobs/{job}`:

| Status | Body                                                         | Meaning                          |
| ------ | ------------------------------------------------------------ | -------------------------------- |
| 200    | `{"job": id, "state": "queued"}`                             | The job waits for another job    |
| 200    | `{"job": id, "state": "running"}`                            | The submission runs              |
| 200    | `{"job": id, "state": "done", "status": int, "result": ...}` | The submission ended             |
| 404    | `{"detail": "No such job"}`                                  | The job is unknown or too old    |

In a job that is done, `status` and `result` are the status code and
the body that `POST /contributions` answers without `background`: 201
with `id` and `url`, 422 with the report, 429 when the review queue is
full, 502 when the sink failed.

`PUT /contributions/{number}` works the same way with
`background=True`: it answers 202 and a job. The `status` of the job is
then one of the answers of [the edit](#edit-a-contribution), for
example 200 or 409. The two routes share the jobs and `max_waiting`.

The job id is a random secret. Only the browser that has the id can
read the result.

| Parameter     | Default | Meaning                                              |
| ------------- | ------- | ---------------------------------------------------- |
| `background`  | `False` | Answer 202 and do the submission in a job            |
| `max_waiting` | 5       | The most jobs that can wait for the running job      |
| `job_ttl`     | 3600    | The seconds that a job stays readable after its end  |

One job runs at a time. If `max_waiting` jobs wait already,
`POST /contributions` answers 429 and removes the files. This refusal
does not count for the rate limit of the client.

> Note: The jobs are kept in the memory of the process. A restart
> loses the jobs that run or wait, and the poll then answers 404. If
> you run more than one replica or process, a poll can reach a process
> that does not know the job. Use `background=True` with one replica
> and one process. Several replicas need a shared store, and this
> library has none.

## Limits

The router protects the review queue with these limits. Each one gives
429.
With `background=True`, the review-queue limit gives 429 in the result
of the job, and `max_waiting` is a third limit.

- Rate limit: each client can submit 10 contributions in each hour.
  Change it with `rate_limit=(attempts, seconds)`.
- Review-queue limit: if 25 contributions wait for review, the router
  refuses new ones. Change it with `Pipeline(..., max_open=25)`.
- Limit for one person: with an `identity`, a person who is not a
  curator can have 5 open contributions. Change it with
  `Pipeline(..., max_open_per_person=5)`.

The router identifies a client by the last entry of the
`X-Forwarded-For` header, else by the peer address. To change this,
give a function to `client_key`.

> Note: The rate limit is kept in the memory of the process. If you
> run more than one replica, each replica counts separately. A restart
> sets the counts to zero.

The intake also has size limits. Give other values to
`contribution_router` to change them:

| Limit             | Default | Applies to                                              |
| ----------------- | ------- | ------------------------------------------------------- |
| `max_files`       | 5000    | The files of one upload, after archive expansion        |
| `max_file_bytes`  | 1 GiB   | One uploaded file or archive, and one file of an archive |
| `max_total_bytes` | 2 GiB   | All the uploaded files, and all the files after expansion |

Set a limit on the request body at the ingress too, a little more than
`max_total_bytes`.

## Disk, not memory

The intake keeps the files on disk, so the memory of a request stays
about the same for 100 MB or 5 GB:

1. Starlette spools each upload part to a temporary file.
2. The router writes each file to a new folder in `tmpdir`. It expands
   an archive one entry at a time and counts the real bytes against the
   limits. It skips symbolic links. It refuses a path that is absolute
   or holds `..`.
3. The validator and the sink get a `FileBundle`. `bundle[path]` reads
   one file. `bundle.path(path)` gives the local file.
4. The LFS store hashes and uploads each tracked file in chunks.
5. When the request ends, the router removes its folder, after a
   success or a failure. With `background=True`, the job removes the
   folder when the job ends.

`tmpdir` is the TMPDIR of the system by default. Starlette spools to
TMPDIR too, so set TMPDIR to a folder with enough space. One upload can
need two times `max_total_bytes` there: the spooled archive and its
files. With `background=True`, the folders of `max_waiting` + 1 jobs
can be there at the same time. In Kubernetes, use an `emptyDir` volume on disk (not
`medium: Memory`, which counts as memory) and set an
`ephemeral-storage` limit.

## A browser client

Use relative paths. This example assumes that the router is under
`/api`.

```javascript
async function post(path, files, fields = {}) {
  const form = new FormData()
  for (const { path: name, file } of files) form.append('files', file, name)
  for (const [key, value] of Object.entries(fields)) {
    if (value.trim()) form.append(key, value.trim())
  }
  const response = await fetch('/api' + path, { method: 'POST', body: form })
  return { status: response.status, body: await response.json() }
}

// files: [{ path: 'my-walls/database.csv', file: File }, ...]
const check = await post('/validate', files)
if (check.status === 200 && check.body.valid) {
  const sent = await post('/contributions', files, {
    name: 'Ada Lovelace',
    email: 'ada@example.org',
    institution: 'EPFL',
  })
  if (sent.status === 201) console.log('Review request:', sent.body.url)
}
```

For a folder, `File.webkitRelativePath` gives the relative path. The
eesd project has a complete client in
[contribute.ts](https://github.com/EPFL-ENAC/eesd-modern-masonry-walls-db/blob/dev/frontend/src/api/contribute.ts).

## Next step

Read [GitHub App](github-app.md) to get the credentials that the sink
needs.
