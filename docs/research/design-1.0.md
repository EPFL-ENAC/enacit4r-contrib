---
status: research
last_updated: 2026-12-15
summary: What version 1.0 of the library does, its public API, and how three branches build it.
---

# Design of version 1.0

This note is the design of `enacit4r-contrib` 1.0. Three agents build
from it at the same time, so it gives the types, the signatures and the
owner of each file. Nothing here exists in the code yet.

Today each project on the library writes its own sign-in, its roles, its
admin page and the edit of an open contribution. resslab-hub wrote all of
this. AREMA wrote the users and the roles with Keycloak. Version 1.0 takes
the good parts of both. A project gives three things:

- A data repository: `owner/name` and a branch.
- A GitHub App on this repository.
- A Keycloak client.

It gets the sign-in, the roles, the pull request, its edit, and the API of
the review page.

## Overview

The parts, and who talks to whom. The boxes marked "project" are not in the
library.

```mermaid
flowchart LR
  subgraph browser["Browser (project)"]
    form["Contribution form"]
    review["Review page"]
    admin["Admin page"]
  end

  subgraph backend["Backend of the project"]
    subgraph lib["enacit4r-contrib 1.0"]
      capi["api.py<br/>send, edit"]
      cur["curation.py<br/>queue, detail"]
      adm["admin.py<br/>account, members, invitations"]
      roles["roles.py<br/>the role of an account"]
      kcm["keycloak.py<br/>token and users"]
      sink["sinks.py<br/>merge rows, open and edit the pull request"]
      ghm["github.py"]
    end
    val["Validators (project)"]
  end

  kc[("Keycloak<br/>realm external")]
  repo[("Data repository<br/>on GitHub")]
  db[("Database<br/>(project)")]

  browser -- "sign-in" --> kc
  form --> capi
  review --> cur
  admin --> adm
  capi --> val
  capi --> sink
  capi --> roles
  cur --> roles
  adm --> roles
  roles --> kcm
  roles -- "permission" --> ghm
  sink --> ghm
  cur --> ghm
  kcm -- "client roles, links" --> kc
  ghm -- "GitHub App" --> repo
  repo -- "after the merge (project)" --> db
```

The life of one contribution, from the form to the database:

```mermaid
sequenceDiagram
  actor C as Contributor
  participant B as Backend (library)
  participant K as Keycloak
  participant G as Data repository
  actor R as Curator

  C->>K: Sign in
  K-->>C: Token
  C->>B: POST /contributions (files)
  B->>B: Role is contributor or more?
  B->>B: Validate the files
  B->>G: Read the tables of the base branch
  B->>G: One branch, one commit, one pull request
  B-->>C: number, head_sha
  G-->>R: Review requested

  R->>B: GET /contributions/{number}
  B->>G: Head tables and base tables
  B-->>R: The new rows and files

  opt Something to fix
    C->>B: PUT /contributions/{number} (files, head_sha)
    alt The branch moved
      B-->>C: 409, load the page again
    else
      B->>G: A new commit on the same pull request
      B-->>C: new head_sha
    end
  end

  R->>G: Approve and merge, on GitHub
  G->>G: The workflow of the project loads the data
```

## How sure the facts are

The facts about Keycloak come from the docs and the source of version
26.8.2, read on 2026-12-15. The version that runs on
`enac-it-sso2.epfl.ch` is not known. When a fact is not proved, the text
says "not sure". The links are in [Sources](#sources).

## 1. Sign-in options

Recommendation: GitHub, and e-mail with a password, for the first release.
Ask OPS to add ORCID. No e-mail code in 1.0.

| Way in                 | What Keycloak does                                  | What it needs                                   | In 1.0              |
| ---------------------- | --------------------------------------------------- | ----------------------------------------------- | ------------------- |
| GitHub                 | It is on the `realm` `external`                     | Nothing new                                     | Yes                 |
| Google                 | It is on the `realm` too                            | Nothing new                                     | Yes, with no work   |
| E-mail with a password | Register, prove the address, reset the password     | Nothing new, this is what AREMA uses            | Yes                 |
| ORCID                  | No ready provider, but the generic OIDC one works   | A new identity provider and one ORCID client    | Yes, when OPS adds it |
| E-mail code            | Nothing in Keycloak 26 sends a code or a link       | An extension on the shared server               | No                  |

The public sign-in page of `external` shows the password form, the
"Register" link, GitHub and Google (seen on 2026-12-15).

### E-mail

resslab-hub sends a code of six digits. Keycloak can't do this alone. Two
extensions do it: `p2-inc/keycloak-magic-link` (Elastic License, not a free
one) and `for-keycloak/email-otp-authenticator`. Each one is a JAR file in
the server that all the projects share. OPS must install it, build the
server again, change the sign-in flow, and do it again at each upgrade.
This cost is too high for the first release.

The password has one good side: a person has one account for all the
projects of the `realm`. A person who has an account in AREMA signs in to
resslab-hub with it.

### ORCID

ORCID works with the generic "OpenID Connect v1.0" provider of Keycloak.
No extension is necessary. ORCID gives the iD (claim `sub`) and the name.
It never gives an e-mail address. At the first sign-in, Keycloak asks the
person for an address (step "Review Profile"). If "Verify email" is on in
the `realm`, the person must then prove this address before they enter.

resslab-hub already signs people in with a free client of the ORCID public
API, so a paid membership is not necessary. Nobody tested it through
Keycloak yet (not sure).

### What OPS must do

On the `realm` `external`, one time:

- [ ] Make sure that the server is 26.3 or later. The account link of
      section 2 needs it.
- [ ] Set "Verify email" to on. Then nobody signs in with an address that
      they did not prove. Roles depend on this.
- [ ] Set "Trust email" to off on the GitHub and Google providers. Keycloak
      does not read if GitHub verified the address.
- [ ] Make sure that the sync mode of these providers is not `force`. With
      `force`, each GitHub sign-in writes the GitHub address over the one of
      the account.
- [ ] Add the ORCID provider: type "OpenID Connect v1.0", alias `orcid`,
      discovery URL `https://orcid.org/.well-known/openid-configuration`,
      scope `openid`, client secret sent as post, "Trust email" off.
- [ ] Make sure that each user has the role `manage-account-links` (or
      `manage-account`) of the client `account`.

For each project and each environment (dev, stage, prod):

- [ ] A public client for the frontend, for example `resslab-dev-ui`, with
      PKCE and the redirect URLs.
- [ ] A confidential client for the backend, for example `resslab-dev-api`,
      with a service account.
- [ ] Five client roles on the backend client: `viewer`, `contributor`,
      `curator`, `admin`, `blocked`.
- [ ] The scope of the frontend client must include the roles of the backend
      client and of `account`. Without it, the roles are not in the token,
      and a block does nothing.
- [ ] The `realm-management` roles `manage-users`, `view-users`,
      `query-users` and `view-clients` for the service account.

The last point gives a lot: with `manage-users`, the backend of one project
can change each account of the `realm`, also the accounts of the other
projects. AREMA has this today. The fine-grained admin permissions of
Keycloak 26.2 can limit a service account to the roles of one client. This
is a question for OPS.

The `github_login` mapper of the [sign-in study](sign-in-keycloak.md) is
not necessary anymore. The backend reads the link itself.

## 2. Linked accounts

Recommendation: Keycloak does the link, the backend only reads it.

### How a user links GitHub or ORCID

The frontend sends the person to Keycloak with the action `idp_link`.
keycloak-js has an option for this:

```javascript
keycloak.login({ action: "idp_link:github" })
```

Keycloak opens GitHub, saves the link and sends the person back.
`keycloak.onActionUpdate` gives the result. For ORCID, the action is
`idp_link:orcid`. The library has no code for this. To remove a link, the
person uses the account page of Keycloak.

This page is "Linked accounts". Nobody tested yet that the users of
`external` see it (not sure).

If someone signs in with GitHub for the first time and the address already
has an account, Keycloak does not merge the two by itself. It asks the
person to link, and wants a proof by e-mail or by password. An account holds one
GitHub link at most.

### How the backend reads the link

`GET /admin/realms/external/users/{id}/federated-identity` gives each link
with `identityProvider`, `userId` and `userName`.

- For GitHub, `userId` is the number of the account and `userName` is the
  login on the day of the sign-in. The library keeps the number. It asks
  GitHub for the login of this number (`GET /user/{account_id}`), then
  reads the permission of this login. So a renamed account works with no
  new sign-in. If another person takes the old login, they get nothing.
- For ORCID, `userId` is the iD.

### Verified e-mails

Keycloak keeps one address per account, with `email_verified`. Several
addresses per account (resslab-hub #402) are not possible. The library
counts the address only when `email_verified` is true.

This is a loss for resslab-hub: today, a person who signs in with a Gmail
address can add their EPFL address and become a contributor. In 1.0, they
change the address of the account in Keycloak, or an admin sets their role.

### How the backend reads the token

The library uses `enacit4r-auth` 0.8.0 for the Keycloak clients, with three
changes around it:

- It reads the claims, not the `User` model. `User` needs a first name and
  a last name, and a GitHub account can have none.
- It makes sure that the token is for a client of the project (claim
  `azp`). The token of another project of the same `realm` is refused.
  `enacit4r-auth` does not do this.
- It keeps the public key of the `realm` in memory. Today `decode_token`
  asks Keycloak for this key at each request, and blocks the event loop
  during the call.

## 3. Roles

Recommendation: keep the strongest source, block with a client role, store
no computed role, and drop `ADMIN_EMAILS`.

### The rule

1. The role of an account is the strongest of its sources.
2. If no source gives a role, a signed-in account is `viewer`.
3. If the account is blocked, it has no role. This wins over each source.
4. The answer has the role and each source with what it gives.

```mermaid
flowchart TD
  start["An account signs in"] --> blocked{"Client role<br/>blocked?"}
  blocked -- "yes" --> none["No role at all"]
  blocked -- "no" --> src["Read the three sources"]
  src --> app["app<br/>client role in the token<br/>needs a verified address"]
  src --> gh["github<br/>permission of the linked account"]
  src --> ac["academic<br/>domain of the verified address"]
  app -- "contributor, curator, admin" --> best["Keep the strongest"]
  gh -- "write, maintain: curator<br/>admin: admin" --> best
  ac -- "contributor" --> best
  best --> found{"At least one?"}
  found -- "yes" --> role["This role, with the list of sources"]
  found -- "no" --> viewer["viewer"]
```

| Source     | Gives                                                   | Read from                                            |
| ---------- | ------------------------------------------------------- | ---------------------------------------------------- |
| `app`      | `contributor`, `curator` or `admin`, set by an admin    | The client roles in the token                        |
| `github`   | `admin` for admin, `curator` for write and maintain     | The permission of the linked account on the data repository |
| `academic` | `contributor`                                           | The domain of the address                            |

The sources `app` and `academic` count only with a verified address. An
admin gives a role to the person who owns the address, so the account must
prove it.

Nothing in the app lowers what GitHub gives. There is no "Automatic" value
like in resslab-hub: no app role means automatic.

### Where each thing lives

| Thing                | Where                                                    | Why                                                        |
| -------------------- | -------------------------------------------------------- | ---------------------------------------------------------- |
| Role set in the app  | Client role `contributor`, `curator` or `admin`          | One of the three at most. The library removes the others   |
| Member of the project | Client role `viewer`                                    | Keycloak can't list the users of one client in a shared `realm`. This role is the list. It gives no right |
| Blocked              | Client role `blocked`                                    | `enabled=false` blocks the person in the full `realm`, so in AREMA too |
| Computed role        | Nowhere, computed at each request                        | If it is written to Keycloak, nobody knows who chose it, and it is wrong after a change on GitHub |

The first `GET /account` of a person writes the `viewer` role (the join).
It writes no other role.

### Cache and delays

All of this is in the memory of the process. Replicas do not share it.

| Value                            | Kept for               | When a change shows                     |
| -------------------------------- | ---------------------- | --------------------------------------- |
| App role and block               | The life of the token  | At the next refresh of the token. The default of Keycloak is 5 minutes, the value of `external` is not known |
| Links of the account             | 10 minutes             | After a link, the frontend calls `GET /account?fresh=true` |
| GitHub permission                | 60 seconds             | In 60 seconds, as today                 |

If GitHub or Keycloak does not answer in 5 seconds, the library keeps the
last value, for one hour at most. Then the source gives nothing. It tries
again after 60 seconds. An outage never makes a request fail.

The routes that change a role or block an account use no cache and not the
token. They read the role of the admin again from Keycloak and from GitHub.
The table below tells why.

### The cases

| Case | What happens | Does the rule hold? |
| ---- | ------------ | ------------------- |
| The join of AREMA gives `app-contributor` to each user | The join writes only `viewer`. So `contributor`, `curator` or `admin` in Keycloak always means "set by an admin" | Yes, with this change |
| An admin removes the app role of someone who is admin on the data repository | The person stays admin, and the page shows "admin (GitHub)". To stop them, block the account or change GitHub | Yes |
| Someone invited as contributor gets write on the data repository later | The strongest wins: curator, from GitHub. In resslab-hub they stayed contributor | Yes |
| Someone loses write, or unlinks GitHub | The GitHub source goes away in 60 seconds (10 minutes for an unlink). The role falls to what the other sources give | Yes |
| A person with an academic address abuses the form | An admin blocks the account. The block wins over the academic source | Yes. A second academic address makes a second account. The rate limit and `max_open` still hold |
| The first admin of a new project | An admin of the data repository signs in with GitHub and is admin at once | Yes |
| An admin with no GitHub account | Another admin sets `admin` in the app. If there is no other admin, OPS gives the client role `admin` in the Keycloak console | Yes |
| A curator from the app who can't merge on GitHub | They see the queue, and they read and edit each contribution, because the App writes the commit. They can't approve or merge. `Access.github_permission` says it, so the page can show it | Yes. Merge from the app is not in 1.0 |
| An admin changes their own row | Refused with 403 `cannot_change_self`, for the role and for the block | Yes |
| The last admin | The admin who acts can't act on their own row, so one admin always stays. A change on GitHub or in the Keycloak console can still remove the last one, and the same place brings them back | Yes, with the next case |
| Admin A blocks admin B, and B still has an old token | With the token alone, B can block A during some minutes, and the project has no admin | **No.** Fix: the admin routes read the role again before they write |
| An app admin blocks an admin of the data repository | It works, because the block wins over each source. Another admin takes the block away | Yes, but it is a choice. See the open questions |
| Someone opens an account with the address of another person, before the invitation | The app role counts only with a verified address. The owner of the address gets the mail, and sets a new password | Yes, with this limit on the `app` source |
| A GitHub account with an academic address that nobody verified | With "Trust email" on, Keycloak says that the address is verified, and the person is contributor | **No.** Fix: OPS sets "Trust email" to off |
| An academic address that belongs to a former student | The address was verified one day, and Keycloak does not ask again | The rule can't see it. The role is only `contributor`, and a curator reads each pull request |

### No `ADMIN_EMAILS`

resslab-hub has this setting for two cases: the first admin, and an admin
with no GitHub account. GitHub covers the first one. The Keycloak console
covers the second one, and the first one too. A third place to look for an
admin is not worth it, and a change of the setting needs a restart.

## 4. Invitations and access requests

Recommendation: invitations in 1.0, kept in Keycloak. Access requests stay
in the project.

| Feature in resslab-hub   | In 1.0 | How                                                         |
| ------------------------ | ------ | ----------------------------------------------------------- |
| Invite an address        | Yes    | A Keycloak account with its role, made before the first sign-in |
| Ask for a higher role    | No     | The project keeps the request and calls `Directory.set_role` |
| Merge two accounts       | No     | The person links GitHub to the account that they want to keep |

`Directory.invite(email, role)` does this:

1. If no account has the address, it creates one in Keycloak, with no
   password.
2. If the address is not verified, it asks Keycloak to send a mail with the
   actions `UPDATE_PASSWORD` and `VERIFY_EMAIL`. The link is good for 7 days.
3. It gives the client roles `viewer` and the role of the invitation. It
   never lowers an app role.

The person can also ignore the link and sign in with GitHub. Keycloak sees
the same address and asks for a proof by e-mail.

The limits:

- The text of the mail is the one of Keycloak, not of the project.
- If the address has a verified account, Keycloak sends nothing. The project
  can send its own mail.
- To take an invitation back, an admin removes the role. The account stays
  in the `realm`, because another project can use it.
- The answer never tells if the address already had an account in another
  project.

An access request needs a message, a status and the name of who decided.
Keycloak has no place for this, and a small store for one feature of one
project is too much. When a second project asks for it, look at it again.

## 5. The pull request

Recommendation: `GitHubPRSink` takes a list of tables, and one method edits
an open contribution. Nothing is stored outside of git.

### Several tables in one contribution

`GitHubPRSink(tables=[...])` takes one `TableMerge` per table. resslab-hub
gives nine.

- If a file of the bundle is at the path of a table, its rows go at the end
  of the table of the base branch.
- Each other file goes in the repository at its own path.
- A bundle must hold one table at least. All is in one commit and one pull
  request.

If one table is refused, nothing is written. The sink refuses these cases
with `Refused`, and the router answers 422 with one issue per problem:

- An id is already in the table, or appears twice.
- A column is not in the table.
- A file, not a table, already exists on the base branch. In the
  `submissions/` mode a contribution could not write over the data. In this
  mode it can, so the sink must look.

The project must keep `allow` narrow. It is the list of the paths that a
stranger can write in the data repository.

### Edit an open contribution

`GitHubPRSink.update` adds a commit on the same pull request. The new
bundle replaces the old one, so the browser sends all the files again.

1. Read the pull request. Refuse it if it is closed, if it comes from a
   fork, or if its branch does not start with `branch_prefix`.
2. Compare `head_sha` with the head of the branch. If it is different, raise
   `BranchMoved`. The router answers 409.
3. For each table, find the ids that this contribution added (see below).
   Call `merge_rows(head_table, new_rows, replace=added_ids)`. This argument
   already exists.
4. Compare the new ids with the current base branch. Another contribution
   can have the same id and be merged since.
5. Delete the files that the pull request added and that the new bundle does
   not have. Never delete a file that the pull request only changed.
6. Commit with `commit_on_branch`. It raises `BranchMoved` too, if the
   branch moves during the work.
7. Write the new list of files and warnings in the body of the pull request.
   A marker line separates it from the part on the contributor, which stays.

The commit keeps the trailers of the first commit. If the editor is not the
submitter, it has one more trailer: `Edited-by: Name <address>`.

### Read a contribution back

`read_contribution` reads a contribution from the pull request:

- The rows: the rows of the head table with an id that is not in the base
  table.
- The files: what the pull request adds, outside of the tables.
- The submitter: the trailers.

The base table is the one of the merge base, the commit where the branch
started. resslab-hub uses the current base branch. Then, if a row leaves
the base branch after the start of the contribution, the page shows this
row as new.

A contribution adds rows. It does not change the rows of other people. But
someone with write access can push such a change on the branch. So
`AddedRows.changed` lists the ids of the base rows that the branch changes
or removes. The review page must show them as a warning.

### Who owns a contribution

The owner is the address in the `Submitted-by` trailer of the first commit
that has one. A later commit can't take the contribution. The branch must
be on the data repository itself: in a fork, each person can write the
trailer that they want. The code of 0.9.0 does not look at this, so
`open_contributions` must do it in 1.0.

| Action                  | Who                                                   |
| ----------------------- | ----------------------------------------------------- |
| Send a contribution     | `contributor` with a verified address                 |
| See the queue           | `curator`                                             |
| Read one contribution   | Its owner, or a `curator`                             |
| Edit one contribution   | Its owner if `contributor` or more, or a `curator`    |

### Limits

- Two open contributions on the same table add rows at the same place. After
  the merge of the first one, git reports a conflict on the second one. A
  curator resolves it on GitHub and keeps the two blocks of rows.
  resslab-hub has the same limit. See the open questions.
- A table can't be in Git LFS, because the sink must read it.
- An edit sends all the files again, also the big ones. The blobs that did
  not change are not written again.

## 6. What stays in the project

- The validators and the rules of the data.
- The frontend: the editor, the review page, the admin page, keycloak-js.
- The load into the database after the merge, and the workflow that starts
  it.
- The rules and the checks of the data repository on GitHub.
- The approval and the merge, which stay on GitHub.
- The access requests, and the mails with the text of the project.
- The verification pull requests of resslab-hub, which change a status
  column. They can use `commit_tree` and `open_pull`.
- The withdrawal of data. The `withdraw/` action goes away with the
  `submissions/` folders. To take rows out, a curator opens a normal pull
  request.

## 7. The public API

### The modules

| Module               | Extra      | New or changed | Job                                        |
| -------------------- | ---------- | -------------- | ------------------------------------------ |
| `account.py`         | none       | New            | The types that the other modules share     |
| `testing_accounts.py` | none      | New            | `FakeDirectory` and `FakePermissions`      |
| `keycloak.py`        | `keycloak` | New            | The token, and the users in Keycloak       |
| `roles.py`           | none       | New            | The role of an account                     |
| `academic.py`        | `keycloak` | New            | Is this address academic?                  |
| `admin.py`           | none       | New            | The routes of the account and admin pages  |
| `curation.py`        | none       | New            | The routes of the review page              |
| `sinks.py`           | none       | Changed        | Several tables, and the edit               |
| `contributions.py`   | none       | Changed        | Read one contribution back                 |
| `tables.py`          | none       | Changed        | `added_rows`                               |
| `repo.py`, `github.py`, `testing.py` | `github` for `github.py` | Changed | Four new reads        |
| `pipeline.py`, `api.py` | none    | Changed        | The edit, and the access                   |
| `drafts.py`          | none       | Same           | The draft pattern does not change          |

### Wire a project

```python
from fastapi import FastAPI

from enacit4r_contrib import Pipeline, TableMerge, contribution_router
from enacit4r_contrib.academic import is_academic
from enacit4r_contrib.admin import account_router, admin_router
from enacit4r_contrib.curation import curation_router
from enacit4r_contrib.github import GitHubRepo
from enacit4r_contrib.keycloak import KeycloakAccounts
from enacit4r_contrib.roles import Roles
from enacit4r_contrib.sinks import GitHubPRSink

repo = GitHubRepo(
    "EPFL-ENAC/my-data",
    app_id=app_id,
    private_key=private_key,
    installation_id=installation_id,
)
accounts = KeycloakAccounts(
    "https://enac-it-sso2.epfl.ch",
    "external",
    "my-app-api",
    client_secret,
    clients=["my-app-ui"],
)
roles = Roles(accounts.account, accounts, permissions=repo, is_academic=is_academic)
tables = [TableMerge("walls/walls.csv"), TableMerge("tests/tests.csv")]
sink = GitHubPRSink(repo, base="main", tables=tables, reviewers="admins")

app = FastAPI()
app.include_router(account_router(roles, accounts))
app.include_router(admin_router(roles, accounts), prefix="/admin")
app.include_router(
    contribution_router(
        Pipeline(validate, sink),
        allow=["walls/*.csv", "tests/**/*.csv"],
        access=roles.current,
    )
)
app.include_router(curation_router(repo, tables, base="main", access=roles.current))
```

### `account.py`, the shared types

This is the full source of the file. The three branches use it as it is.

```python
"""The types that the sign-in, the roles and the routers share.

This module imports nothing from the library and needs no extra."""

from dataclasses import dataclass
from typing import Literal, Protocol

Role = Literal["viewer", "contributor", "curator", "admin"]
AppRole = Literal["contributor", "curator", "admin"]
Source = Literal["app", "github", "academic"]

ROLE_ORDER: tuple[Role, ...] = ("viewer", "contributor", "curator", "admin")
"""From the weakest to the strongest."""


@dataclass(frozen=True)
class Identity:
    """An account of a provider, linked to an account of the project."""

    provider: str  # the alias in Keycloak: "github", "orcid"
    subject: str  # the id that never changes: a GitHub number, an ORCID iD
    username: str = ""


@dataclass(frozen=True)
class Account:
    """A person who signed in, as Keycloak knows them."""

    id: str
    email: str = ""
    email_verified: bool = False
    name: str = ""
    app_role: AppRole | None = None  # set by an admin, never by the library
    member: bool = False  # joined this project
    blocked: bool = False

    @property
    def verified_email(self) -> str:
        """The address in lower case, or "" when nobody proved it."""
        return self.email.strip().lower() if self.email_verified else ""


@dataclass(frozen=True)
class Grant:
    """What one source gives. `detail` tells why: "write", "epfl.ch"."""

    source: Source
    role: Role
    detail: str = ""


@dataclass(frozen=True)
class Access:
    """The role of an account, and where it comes from."""

    account: Account
    role: Role | None  # None: the account is blocked
    grants: tuple[Grant, ...] = ()  # also filled for a blocked account
    github_login: str | None = None
    github_permission: str | None = None

    def at_least(self, minimum: Role) -> bool:
        if self.role is None:
            return False
        return ROLE_ORDER.index(self.role) >= ROLE_ORDER.index(minimum)


@dataclass(frozen=True)
class Collaborator:
    id: str  # the GitHub number, as text
    login: str
    permission: str  # one of repo.ROLES


class Directory(Protocol):
    """The accounts of the project. `keycloak.KeycloakAccounts` is the real one,
    `testing_accounts.FakeDirectory` is the one in memory.

    Each method with an `account_id` raises KeyError when it does not exist."""

    async def members(self) -> list[Account]:
        """Each account that joined the project or was invited."""
        ...

    async def get(self, account_id: str) -> Account:
        """The account as it is now, not as the token says."""
        ...

    async def identities(self, account_id: str) -> list[Identity]: ...

    async def join(self, account_id: str) -> None:
        """Make the account a member. Do nothing if it is one."""
        ...

    async def set_role(self, account_id: str, role: AppRole | None) -> None:
        """Replace the app role. None removes it."""
        ...

    async def set_blocked(self, account_id: str, blocked: bool) -> None: ...

    async def invite(self, email: str, role: AppRole) -> bool:
        """Give `role` to the address, and create its account if necessary.
        Never lower an app role. Return True when a mail was sent."""
        ...


class Permissions(Protocol):
    """Who can do what on the data repository. `github.GitHubRepo` is the real
    one, `testing.FakeRepo` and `testing_accounts.FakePermissions` the fakes."""

    async def permission(self, login: str) -> str:
        """One of `repo.ROLES`, "none" for an unknown login."""
        ...

    async def login_of(self, user_id: str) -> str | None:
        """The current login of a GitHub number, None when it does not exist."""
        ...

    async def collaborators(self) -> list[Collaborator]: ...
```

### `testing_accounts.py`, the fakes

This is the full source too. The tests of the three branches use it.

```python
"""In-memory `Directory` and `Permissions`, for your own tests."""

from dataclasses import dataclass, field, replace

from enacit4r_contrib.account import (
    ROLE_ORDER,
    Account,
    AppRole,
    Collaborator,
    Identity,
)


@dataclass
class FakeDirectory:
    accounts: dict[str, Account] = field(default_factory=dict)
    links: dict[str, list[Identity]] = field(default_factory=dict)
    invited: list[tuple[str, AppRole]] = field(default_factory=list)
    fail_on: str | None = None

    def _maybe_fail(self, method: str) -> None:
        if self.fail_on == method:
            raise RuntimeError(f"{method} failed (fail_on)")

    def add(self, account: Account, *links: Identity) -> Account:
        self.accounts[account.id] = account
        self.links[account.id] = list(links)
        return account

    async def members(self) -> list[Account]:
        self._maybe_fail("members")
        return [a for a in self.accounts.values() if a.member]

    async def get(self, account_id: str) -> Account:
        self._maybe_fail("get")
        return self.accounts[account_id]

    async def identities(self, account_id: str) -> list[Identity]:
        self._maybe_fail("identities")
        return list(self.links[account_id])

    async def join(self, account_id: str) -> None:
        self._maybe_fail("join")
        self._change(account_id, member=True)

    async def set_role(self, account_id: str, role: AppRole | None) -> None:
        self._maybe_fail("set_role")
        self._change(account_id, app_role=role)

    async def set_blocked(self, account_id: str, blocked: bool) -> None:
        self._maybe_fail("set_blocked")
        self._change(account_id, blocked=blocked)

    async def invite(self, email: str, role: AppRole) -> bool:
        self._maybe_fail("invite")
        self.invited.append((email, role))
        address = email.strip().lower()
        found = next(
            (a for a in self.accounts.values() if a.email.lower() == address), None
        )
        account = found or self.add(Account(f"invited-{len(self.invited)}", address))
        current = account.app_role
        if current and ROLE_ORDER.index(current) > ROLE_ORDER.index(role):
            role = current
        self._change(account.id, app_role=role, member=True)
        return not account.email_verified

    def _change(self, account_id: str, **values) -> None:
        self.accounts[account_id] = replace(self.accounts[account_id], **values)


@dataclass
class FakePermissions:
    logins: dict[str, str] = field(default_factory=dict)  # GitHub number -> login
    permissions: dict[str, str] = field(default_factory=dict)  # login -> role
    fail_on: str | None = None

    def _maybe_fail(self, method: str) -> None:
        if self.fail_on == method:
            raise RuntimeError(f"{method} failed (fail_on)")

    async def permission(self, login: str) -> str:
        self._maybe_fail("permission")
        return self.permissions.get(login, "none")

    async def login_of(self, user_id: str) -> str | None:
        self._maybe_fail("login_of")
        return self.logins.get(user_id)

    async def collaborators(self) -> list[Collaborator]:
        self._maybe_fail("collaborators")
        return [
            Collaborator(number, login, self.permissions[login])
            for number, login in self.logins.items()
            if login in self.permissions
        ]
```

### `keycloak.py`

```python
from collections.abc import Awaitable, Callable, Sequence

from enacit4r_contrib.account import Account


class KeycloakAccounts:
    """The token of a request to an `Account`, and the `Directory` in Keycloak."""

    account: Callable[..., Awaitable[Account | None]]
    """A FastAPI dependency. No token or a bad token gives None."""

    def __init__(
        self,
        url: str,
        realm: str,
        client_id: str,
        client_secret: str,
        *,
        clients: Sequence[str],
        invite_redirect: str | None = None,
        invite_seconds: int = 7 * 24 * 3600,
        github: str = "github",
    ) -> None:
        """client_id: the backend client, which holds the five roles.
        clients: the frontend clients. A token with another `azp` is refused.
        invite_redirect: where the link of the mail sends the person after."""
```

It also has each method of `Directory`. Points for the builder:

- Make the clients with `KeycloakService` and `KeycloakAdminService` of
  `enacit4r-auth`, then use `keycloak_openid` and `kc_admin` directly. The
  methods of `KeycloakAdminService` fail for a user with no name.
- python-keycloak has an async version of each call (`a_get_users`,
  `a_assign_client_role`, `a_get_user_social_logins`,
  `a_send_update_account`). Use these. The others block the event loop.
- Give the key to `decode_token(token, key=...)`. Read the key again when a
  signature is wrong, once a minute at most.
- `members()` makes one call per role (`a_get_client_role_members`), not one
  per user. Read all the pages: without `max`, Keycloak can cut the list.
- The five client roles must exist. If one is missing, raise an error with
  its name at the first call.

### `roles.py` and `academic.py`

```python
import time
from collections.abc import Awaitable, Callable, Sequence

from enacit4r_contrib.account import Access, Account, Directory, Permissions, Role


def resolve(
    account: Account,
    *,
    github_login: str | None = None,
    github_permission: str | None = None,
    academic: bool = False,
) -> Access:
    """The rule of section 3, with no call and no cache."""


class Roles:
    current: Callable[..., Awaitable[Access | None]]
    """A FastAPI dependency: the access of the person, None with no sign-in."""

    def __init__(
        self,
        account: Callable[..., Awaitable[Account | None]],
        directory: Directory,
        *,
        permissions: Permissions | None = None,
        is_academic: Callable[[str], bool] | None = None,
        permission_seconds: float = 60,
        identity_seconds: float = 600,
        stale_seconds: float = 3600,
        timeout: float = 5,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """permissions=None: no GitHub source. is_academic=None: no academic one."""

    def require(self, minimum: Role) -> Callable[..., Awaitable[Access]]:
        """A dependency: 401 `sign_in`, 403 `blocked`, or 403 `needs_<minimum>`."""

    def reviewer(self, minimum: Role = "curator") -> Callable[..., Awaitable[str]]:
        """The `reviewer` dependency of `review_router`: it returns the name and
        the address of the person."""

    async def access(self, account: Account, *, fresh: bool = False) -> Access:
        """fresh=True reads the account, its links and GitHub again."""

    async def access_all(self, accounts: Sequence[Account]) -> list[Access]:
        """For the admin page. It calls `collaborators()` once, and
        `permission()` only for a linked login that is not in the list."""

    def forget(self, account_id: str) -> None:
        """Drop what the cache holds on this account."""


def is_academic(email: str, extra_domains: Sequence[str] = ()) -> bool:
    """In `academic.py`. The rules of `auth/roles.py` of resslab-hub: the swot
    list, its stoplist, and the extra domains first."""
```

To add domains, give
`is_academic=lambda email: is_academic(email, ["empa.ch"])`.

### `admin.py`

```python
from fastapi import APIRouter

from enacit4r_contrib.account import Directory
from enacit4r_contrib.roles import Roles


def account_router(roles: Roles, directory: Directory) -> APIRouter: ...


def admin_router(roles: Roles, directory: Directory) -> APIRouter: ...
```

| Route                             | Who       | What it does                                          |
| --------------------------------- | --------- | ----------------------------------------------------- |
| `GET /account`                    | Signed in | The access of the person. Writes the join if necessary. `?fresh=true` skips the cache. A blocked person gets 200 and `role: null`, and no join |
| `GET /admin/accounts`             | `admin`   | The access of each member                             |
| `PATCH /admin/accounts/{id}`      | `admin`   | `{"app_role": "curator"}`, `{"app_role": null}`, `{"blocked": true}`. Gives the new access |
| `POST /admin/invitations`         | `admin`   | `{"email": ..., "role": ...}`. Gives `{"mailed": true}` |

`PATCH` answers 403 `cannot_change_self` on the row of the admin, and 404
for an account that is not a member. `PATCH` and `POST` call
`roles.access(admin, fresh=True)` first. An access in JSON:

```json
{
  "id": "0d5c...",
  "name": "Ada Lovelace",
  "email": "ada@epfl.ch",
  "email_verified": true,
  "role": "admin",
  "blocked": false,
  "app_role": "contributor",
  "grants": [
    { "source": "app", "role": "contributor", "detail": "" },
    { "source": "github", "role": "admin", "detail": "admin" }
  ],
  "github_login": "ada",
  "github_permission": "admin"
}
```

### `tables.py` and `repo.py`

```python
from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class AddedRows:
    header: list[str]
    rows: list[dict[str, str]]  # column -> cell, in the order of the table
    changed: list[str]  # ids of base rows that the head changes or removes


def added_rows(head: bytes, base: bytes, *, id_column: str = "id") -> AddedRows:
    """The rows of `head` with an id that `base` does not have. Compare the
    cells by column name, so the order of the columns does not count."""


class RepoReads:
    """The new reads of `GitHubRepo` and `FakeRepo`, with `login_of` and
    `collaborators` of `Permissions`."""

    async def merge_base(self, base: str, head: str) -> str:
        """The commit where `head` started from the branch `base`."""

    async def tree(self, ref: str) -> Mapping[str, str]:
        """Each file path at `ref`, with its blob sha."""
```

`RepoReads` is only for this note. The two methods go in the `Repo`
protocol, because the sink needs them. `TableMerge`, `merge_rows`,
`table_ids` and `duplicate_id_issues` do not change.

`Permissions` moves to `account.py`. `repo.py` imports it from there, so
the old import still works. `FakeRepo` gets one more field:
`logins: dict[str, str]`, from a GitHub number to a login.

### `sinks.py` and `pipeline.py`

```python
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

from enacit4r_contrib.account import Account
from enacit4r_contrib.issues import Issue, Report
from enacit4r_contrib.lfs import LfsStore
from enacit4r_contrib.pipeline import Bundle, Contributor, Sink, Validator
from enacit4r_contrib.repo import Repo
from enacit4r_contrib.tables import TableMerge


@dataclass(frozen=True)
class Receipt:
    id: str
    url: str
    number: int | None = None  # new: the pull request
    head_sha: str = ""  # new: give it back to the next edit


class Refused(Exception):
    """The sink can't take this bundle. The router answers 422."""

    issues: list[Issue]


class GitHubPRSink:
    def __init__(
        self,
        repo: Repo,
        *,
        base: str,
        tables: Sequence[TableMerge],
        branch_prefix: str = "contrib/",
        reviewers: Sequence[str] | Literal["admins"] = (),
        title: str = "Data contribution",
        today: Callable[[], date] = date.today,
        lfs: LfsStore | None = None,
    ) -> None:
        """tables: one at least, each with its own path.
        reviewers="admins": each admin of the data repository."""

    async def submit(
        self, bundle: Bundle, contributor: Contributor, report: Report
    ) -> Receipt: ...

    async def update(
        self,
        number: int,
        head_sha: str,
        bundle: Bundle,
        editor: Account,
        report: Report,
    ) -> Receipt:
        """Raise `NotAContribution`, `BranchMoved` or `Refused`. The caller
        makes sure that the editor has the right to edit."""

    async def open_count(self) -> int: ...


class Pipeline:
    def __init__(
        self, validate: Validator, sink: Sink, *, max_open: int = 25
    ) -> None: ...

    async def update(
        self,
        number: int,
        head_sha: str,
        bundle: Bundle,
        editor: Account,
        intake: Sequence[Issue] = (),
    ) -> tuple[Report, Receipt | None]:
        """Validate, then `sink.update`. `max_open` does not count here. Raise
        TypeError when the sink has no `update`, like `DraftSink`."""
```

`Receipt`, `Refused` and `Pipeline` are in `pipeline.py`. `Pipeline.check`
and `Pipeline.submit` do not change.

### `contributions.py` and `curation.py`

```python
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from fastapi import APIRouter

from enacit4r_contrib.account import Access, Account
from enacit4r_contrib.repo import Contribution, PullFile, Repo
from enacit4r_contrib.tables import AddedRows, TableMerge


class NotAContribution(Exception):
    """Closed, from a fork, or with a branch that the library did not make."""


@dataclass(frozen=True)
class ContributionDetail:
    contribution: Contribution
    tables: dict[str, AddedRows]  # path -> rows, only the tables that changed
    files: list[PullFile]  # the other files


async def get_contribution(
    repo: Repo, number: int, *, base: str, branch_prefix: str = "contrib/"
) -> Contribution:
    """One open contribution. Raise `NotAContribution`."""


async def read_contribution(
    repo: Repo,
    number: int,
    tables: Sequence[TableMerge],
    *,
    base: str,
    branch_prefix: str = "contrib/",
) -> ContributionDetail: ...


def is_owner(contribution: Contribution, account: Account) -> bool:
    """The verified address of the account is the one of `Submitted-by`."""


def curation_router(
    repo: Repo,
    tables: Sequence[TableMerge],
    *,
    base: str,
    access: Callable[..., Awaitable[Access | None]],
    branch_prefix: str = "contrib/",
    list_seconds: float = 60,
) -> APIRouter:
    """In `curation.py`. `access` is `Roles.current`."""
```

`open_contributions` keeps its signature. It now leaves out a pull request
from a fork.

| Route                                      | Who              | What it gives                                  |
| ------------------------------------------ | ---------------- | ---------------------------------------------- |
| `GET /contributions`                       | `curator`        | The open contributions, newest first, kept for 60 seconds. `?fresh=true` skips the cache |
| `GET /contributions/{number}`              | Owner, `curator` | The `ContributionDetail`, `head_sha` and `mine` |
| `GET /contributions/{number}/files/{path}` | Owner, `curator` | The bytes of one file that the pull request adds. Any other path gives 404 |

The detail is kept for 10 minutes, with the head sha as key, so a new
commit makes a new entry. Use `{number:int}` in the paths. Then
`/contributions/jobs/{job}` of `contribution_router` still works.

### `contribution_router`

One new argument, `access`, a dependency that gives `Access | None`
(`Roles.current`). Without it, the router works as in 0.9.0. With it:

- `POST /contributions` needs `contributor` and a verified address. The
  name and the address of the account replace the ones of the form. A
  project can't give `access` and `identity` together.
- `PUT /contributions/{number}` edits. It takes the same `files` and one
  field `head_sha`, and no field for the contributor. It answers 200 with
  the report, `id`, `url`, `number` and `head_sha`. With `background=True`,
  it answers 202 and a job, as `POST` does.
- `POST /validate` stays open to each visitor.

| Answer of `PUT` | When                                                    |
| --------------- | ------------------------------------------------------- |
| 401             | No sign-in                                              |
| 403             | Blocked, not the owner and not a curator, or an address that is not verified |
| 404             | `NotAContribution`                                      |
| 409             | `BranchMoved`: the person must load the page again      |
| 422             | The report has errors, or `Refused`                     |
| 429             | The rate limit, the same as `POST`                      |
| 502             | GitHub failed                                           |

`POST /contributions` also answers 422 for `Refused`. In 0.9.0, a duplicate
id that only the sink saw was a 502.

### Breaking changes for a project on 0.9.0

| Change                                                        | What to do                                                  |
| ------------------------------------------------------------- | ----------------------------------------------------------- |
| The `ingest/` and `withdraw/` actions and `ingest.py` are gone | Remove the workflows. Load the data from the merged tables, or stay on 0.9.0 |
| `GitHubPRSink(folder=...)` and the `submissions/` mode are gone | Give `tables=[...]`                                         |
| `GitHubPRSink(table=t)`                                       | `tables=[t]`                                                |
| The sink refuses a file that exists on the base branch        | Give a new name to the file                                 |
| `identity.github_reviewer` and `keycloak_github_login` are gone | `Roles.reviewer()`                                         |
| A custom `Permissions` or `Repo` class                        | Add `login_of` and `collaborators`, or `merge_base` and `tree` |
| `TableError` and `DuplicateIds` from `GitHubPRSink.submit`    | Catch `Refused`. `merge_rows` still raises them             |
| `open_contributions` leaves out the forks                     | Nothing                                                     |

An open pull request with a `submissions/` folder must be merged or closed
before the upgrade. Projects with the draft pattern change nothing, except
the `reviewer` if it was `github_reviewer`.

### The extra `keycloak`

```toml
[project.optional-dependencies]
keycloak = [
    "enacit4r-auth @ git+https://github.com/EPFL-ENAC/enacit4r-auth@0.8.0",
    "pyswot>=0.6,<1",
]

[tool.hatch.metadata]
allow-direct-references = true
```

`enacit4r-auth` is not on PyPI, so the dependency is a git link. It resolves
together with the `github` extra on Python 3.12 (tested on 2026-12-15). A
project that also has `enacit4r-auth` must use the same tag.

## Work split

### The shared module

The shared types are in `enacit4r_contrib/account.py`.
`feat/keycloak-accounts` creates it. Its first commit has only
`account.py` and `testing_accounts.py`, copied from this note. The two
other branches take this commit with `git cherry-pick` before they start.
Then the three branches have the same files, and the merge has no conflict.

No branch changes these two files after. If a type is wrong, the branch
stops and says it.

```mermaid
flowchart LR
  types["First commit<br/>account.py<br/>testing_accounts.py"]
  kc["feat/keycloak-accounts<br/>sign-in, users, invitations"]
  ro["feat/roles<br/>roles, admin routes"]
  pr["feat/pr-first<br/>pull request, edit, review routes"]
  wire["Wiring<br/>__init__.py, docs, 1.0.0"]
  types --> kc
  types -- "cherry-pick" --> ro
  types -- "cherry-pick" --> pr
  kc --> wire
  ro --> wire
  pr --> wire
```

### Who owns what

| Branch                   | Code                                                                                   | Tests                                                       | Docs                                                             |
| ------------------------ | -------------------------------------------------------------------------------------- | ----------------------------------------------------------- | ---------------------------------------------------------------- |
| `feat/keycloak-accounts` | `account.py`, `testing_accounts.py`, `keycloak.py`, `pyproject.toml` (the extra, and the version 1.0.0), `uv.lock` | `test_account.py`, `test_testing_accounts.py`, `test_keycloak.py` | `sign-in.md`                                               |
| `feat/roles`             | `roles.py`, `academic.py`, `admin.py`, removes `identity.py`                            | `test_roles.py`, `test_academic.py`, `test_admin.py`, removes `test_identity.py` | `roles.md` (new)                            |
| `feat/pr-first`          | `sinks.py`, `tables.py`, `contributions.py`, `curation.py`, `repo.py`, `github.py`, `testing.py`, `pipeline.py`, `api.py`, `trailers.py`, `lfs.py`, removes `ingest.py`, `ingest/`, `withdraw/` | `test_sinks.py`, `test_tables.py`, `test_contributions.py`, `test_curation.py`, `test_github.py`, `test_testing.py`, `test_pipeline.py`, `test_api.py`, `test_background.py`, `test_trailers.py`, `test_lfs.py`, `test_memory.py`, removes `test_ingest_action.py`, `test_ingest_lib.py`, `test_withdraw_action.py` | `sinks.md`, `tables.md`, `curation.md`, `http-api.md`, `github-app.md`, `testing.md`, removes `ingest.md`, `withdraw.md` |
| Wiring, after the merge of the three | `__init__.py` | `test_wiring.py`: the example of section 7 with the fakes   | `CHANGELOG.md`, `README.md`, `CLAUDE.md`, `zensical.toml`, `index.md`, `getting-started.md`, `drafts.md`, `adopt.md` |

Code is in `enacit4r_contrib/`, tests in `tests/`, docs in `docs/`. The
files that are in no list do not change: `drafts.py`, `bundle.py`,
`issues.py` and their tests, and `docs/validators.md`.

### What each branch takes from the others

| Branch                   | Uses                                                                        | Does not wait for                              |
| ------------------------ | --------------------------------------------------------------------------- | ---------------------------------------------- |
| `feat/keycloak-accounts` | `Account`, `Identity`, `Directory`                                          | The roles. It never computes a role            |
| `feat/roles`             | `Account`, `Directory`, `Permissions`, and the two fakes                    | Keycloak and GitHub. It adds no dependency: `pyswot` comes from the first branch |
| `feat/pr-first`          | `Access`, `Account`, `Collaborator`. `access` is a dependency like any other | `roles.py`. Its tests give a function that returns an `Access` |

`feat/roles` needs `pyswot` for its tests. Until the merge, it runs them
with `uv run --with "pyswot>=0.6,<1" pytest` and skips `test_academic.py`
when the package is missing (`pytest.importorskip`).

### Before the wiring

- `make docs-build` fails on `feat/pr-first`, because the nav and some pages
  still link to `ingest.md` and `withdraw.md`. This is expected. The wiring
  branch fixes it. `make test` and `make lint` must pass on each branch.
- `feat/pr-first` must keep each name that `__init__.py` imports.
- Merge in this order: `feat/keycloak-accounts`, `feat/roles`,
  `feat/pr-first`, then the wiring.

## Open questions

Each question has the choice that this note makes. The builders use this
choice until there is an answer.

For Pierre:

1. Is it fine to drop `ADMIN_EMAILS`? This note: yes.
2. Can an app admin block an admin of the data repository? This note: yes,
   because the block wins over each source. The other choice is to refuse
   it in the app, and to change GitHub first.
3. Is it fine that resslab-hub keeps its own table for the access requests?
   This note: yes.
4. If a person changes the address of the account, they lose their open
   contributions. A trailer with the Keycloak id fixes this, but puts this
   id in a public repository. This note: accept the loss, a curator can
   still edit.
5. eesd-modern-masonry-walls-db uses the `submissions/` mode, because its
   main file is an xlsx. Does it stay on 0.9.0, or move to CSV tables? This
   note: it stays on 0.9.0.
6. Two open contributions on the same table conflict after the first merge.
   Must the library make the merge commit for the curator? This note: not
   in 1.0.
7. The key cache, the `azp` test and the users with no name are problems of
   `enacit4r-auth`. Do you want to fix them there after 1.0?

For OPS:

1. Which version of Keycloak runs on `enac-it-sso2.epfl.ch`?
2. Are "Verify email" on, "Trust email" off and the sync mode not `force`?
   AREMA shares the `realm`, so a change touches its users too.
3. Can you add ORCID, and which ORCID record owns the client? A lab or a
   team record is better than a personal one.
4. Can fine-grained admin permissions limit the service account of a project
   to its own client roles?
5. How long does an access token live on `external`? This is how long a
   block takes to work.
6. Can each user link an account, and see the "Linked accounts" page?
7. Is an extension for the e-mail code possible later?
8. Can EPFL people sign in to `external` with their EPFL account (Entra ID)?

## Sources

- Keycloak: [server administration](https://www.keycloak.org/docs/latest/server_admin/),
  [release notes](https://www.keycloak.org/docs/latest/release_notes/),
  [admin REST API](https://www.keycloak.org/docs-api/latest/rest-api/index.html),
  [account linking](https://github.com/keycloak/keycloak/blob/26.8.2/docs/documentation/server_development/topics/identity-brokering/account-linking.adoc),
  [fine-grained permissions](https://github.com/keycloak/keycloak/blob/26.8.2/docs/documentation/server_admin/topics/admin-console-permissions/fine-grain-v2.adoc),
  [GitHub provider](https://github.com/keycloak/keycloak/blob/26.8.2/services/src/main/java/org/keycloak/social/github/GitHubIdentityProvider.java),
  ["Verify email"](https://github.com/keycloak/keycloak/blob/26.8.2/services/src/main/java/org/keycloak/authentication/requiredactions/VerifyEmail.java).
- keycloak-js: [the login options](https://github.com/keycloak/keycloak-js/blob/main/lib/keycloak.d.ts).
- E-mail code: [keycloak-magic-link](https://github.com/p2-inc/keycloak-magic-link),
  [email-otp-authenticator](https://github.com/for-keycloak/email-otp-authenticator).
- ORCID: [discovery document](https://orcid.org/.well-known/openid-configuration),
  [OpenID Connect guide](https://github.com/ORCID/ORCID-Source/blob/main/orcid-web/ORCID_AUTH_WITH_OPENID_CONNECT.md).
- GitHub: [get a user by id](https://docs.github.com/en/rest/users/users#get-a-user-using-their-id),
  [collaborators](https://docs.github.com/en/rest/collaborators/collaborators).
- EPFL: [enacit4r-auth 0.8.0](https://github.com/EPFL-ENAC/enacit4r-auth/tree/0.8.0),
  the docs and the code of resslab-hub and AREMA, and the wiki page
  "Keycloak SSO - EPFL login". The wiki names only the realms `EPFL` and
  `EPFL_inside`, so it needs an update for `external`.
