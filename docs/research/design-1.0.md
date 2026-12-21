---
status: research
last_updated: 2026-12-21
summary: What versions 0.10.0 and 1.0.0 of the library do, their public API, and which branch builds what.
---

# Design of 0.10.0 and 1.0.0

This note is the design of the next releases of `enacit4r-contrib`. The
agents build from it, so it gives the types, the signatures and the owner
of each file. Nothing here exists in the code yet.

Today each project on the library writes its own sign-in, its roles, its
admin page and the edit of an open contribution. resslab-hub wrote all of
this. AREMA wrote the users and the roles with Keycloak. The library takes
the good parts of both.

This is the second version of the note, after the
[review of guilbep](https://github.com/EPFL-ENAC/enacit4r-contrib/pull/15),
two ideas of Yannick Marcon and the decisions of Pierre.

## The releases

| Release | What is in it | What a project gives | When |
| ------- | ------------- | -------------------- | ---- |
| 0.10.0  | The pull request part alone: real tables, edit, read back, refresh. No Keycloak, no accounts, no roles | A data repository and a GitHub App. Its own sign-in, if it has one | Now, in [three steps](#work-split) |
| The next one | The accounts and the roles | A Keycloak client too | After the [Keycloak test](#the-keycloak-test) |
| 1.0.0   | The same code, with a stable API | The same | When resslab-hub and eesd both run it in production |

The three ship only the GitHub classes. The code stays ready for another git
host, see [The git host](#the-git-host).

Two projects test 0.10.0:

- resslab-hub. The contributor gives the ids. One contribution adds rows to
  nine tables at most.
- eesd, the modern masonry walls project (`eesd-modern-masonry-walls-db`,
  with its data package `mmw-data`). The CSVs of its data repository are the
  master copy. The ids are a counter, the photos get a new name, and the
  main CSV has four header rows.

To build 0.10.0, read the git host, sections 5, 6 and 7, then the work
split. Sections 1 to 4 are for after the Keycloak test.

## Overview

The path of a contribution in 0.10.0:

| Step         | Who         | What happens                                                              |
| ------------ | ----------- | ------------------------------------------------------------------------- |
| Form         | Contributor | Sends the files                                                           |
| Checks       | Library     | The size caps, then the validator of the project                          |
| Prepare      | Project     | Its `prepare` function gives the final rows, ids and file names           |
| Pull request | Library     | One branch, one commit, one pull request with the final data              |
| Review       | Curator     | Reads the new rows and files. The owner or a curator can edit             |
| Merge        | Curator     | On GitHub                                                                 |
| Refresh      | Library     | Puts an open contribution on top of the new base branch. At once when a curator opens it, and 10 minutes after the last merge for the others |
| Load         | Project     | Its own workflow loads the merged tables. No workflow pushes to the base branch |

![The path of a contribution: form, checks, prepare, pull request, review, merge, load. An edit adds a commit on the same pull request. The refresh puts the other open contributions on top of the new base.](img/design-1.0-path.png)

The main modules are below. The ones in the dashed box come after the
Keycloak test. The red line is the identity: in 0.10.0 the project gives it,
later `roles.py` does.

![The modules of the library. In 0.10.0, api.py, curation.py, sinks.py and github.py, with the refresh action on GitHub. After the Keycloak test, admin.py, roles.py and keycloak.py.](img/design-1.0-modules.png)

## How sure the facts are

The facts about Keycloak come from the docs and the source of version
26.8.2, read on 2026-12-15. The version that runs on
`enac-it-sso2.epfl.ch` is not known. When a fact is not proved, the text
says "not sure" or "not tested". The links are in [Sources](#sources).

## The git host

Decided: the git host can change. 0.10.0 ships only the GitHub classes, but
the library must work with GitLab one day. This need comes from Yannick
Marcon. The team already has a group on `gitlab.epfl.ch`.

Recommendation: only `github.py` knows GitHub. All the other modules use the
protocols `Repo` and `Permissions`. `lfs.py` follows the Git LFS
specification, so it works with each LFS server. It gets
[its own extra](#the-extra-lfs), so a project on another host does not
install the GitHub packages.

In this note, "pull request" is also the merge request of GitLab.

### Each place that knows GitHub

| Place | What goes in the protocol | What stays in the GitHub class or file |
| ----- | ------------------------- | -------------------------------------- |
| The merge commit of the refresh | `Repo.merge_commit`. It says the result: two parents, the tree of the base with these files, and `BranchMoved` | The Git Data API |
| The read from the merge base | `merge_base`, `tree`, `get_blob` | The compare call, the limit of the list of files |
| The commits of `submit` and of the edit | `create_branch_commit`, `commit_on_branch`, `BranchExists`, `BranchMoved` | The tree requests of 2 MiB, one request per binary file, the 422 |
| The pull requests | `PullInfo`, with `fork` in place of a compare of names | The states, the pages, the logins |
| The permission that gives a role | `Permissions.user` and `HostUser.role`, which is already `admin`, `curator` or None | The words `write`, `maintain`, `admin`, and what each one gives |
| The linked login | `Permissions.host`, the alias in Keycloak, and the number of the account | `GET /user/{account_id}` |
| The token | Nothing. The project gives it when it builds the class | The App, or a token |
| The action of the refresh | The command `python -m enacit4r_contrib.refresh`, for one number or for all | `refresh/action.yml`, the workflow with its wait and its `concurrency` group, the App token |
| The paths that nobody can write | The rule of the dot, in `sinks.py`. It names no host: `.github/` and `.gitlab-ci.yml` both start with a dot | The permission "Workflows" of the App |
| The CI job for the ids | The command `python -m enacit4r_contrib.ids` | `check-ids/action.yml`, the number of the pull request |
| Git LFS | `LfsStore(url, credentials, patterns)`, as today | Nothing. The project gives the URL of the server |
| The names | `PullRequestSink` in place of `GitHubPRSink`. The role source is `host`, and the JSON has `host_login` and `host_permission` | `GitHubRepo`, and the extra `github` |

`identity.py` also names GitHub. Only the draft pattern uses it, and it goes
away with the roles. Until then, nobody adds something to it.

When a project changes its host, it changes one object in its Python code:
`GitHubRepo(...)` becomes `GitLabRepo(...)`. Outside of the code, it also
changes the CI file that runs the two commands, the provider in Keycloak, and
the URL of LFS if the host is the LFS server. The open contributions do not
move, so it merges or closes them before.

### What a GitLab class must do

Nobody builds it now. This table is only to make sure that the protocol
fits. The facts come from the docs and the source of GitLab, read on
2026-12-16. Nobody called a real GitLab. The paths start with
`/projects/:id`.

| Method | What GitLab has | Sure? |
| ------ | --------------- | ----- |
| `head` | `GET /repository/branches/:branch` | Yes |
| `merge_base` | `GET /repository/merge_base` with two `refs[]` | Yes |
| `tree` | `GET /repository/tree?recursive=true`, with the blob sha of each file. 100 files per page at most, so 5,000 files are 50 requests | Yes |
| `get_file`, `get_blob` | `GET /repository/files/:path/raw` and `GET /repository/blobs/:sha/raw` | Yes |
| `create_branch_commit`, `commit_on_branch` | `POST /repository/commits` makes one commit with many files, but it does not fit. See below. Use `git push` | Not tested on GitLab |
| `merge_commit` | No call of the API makes a commit with two parents. Use `git push` | Not tested on GitLab |
| `delete_branch` | `DELETE /repository/branches/:branch` | Yes |
| `open_pull`, `get_pull`, `open_pulls`, `update_pull_body` | The merge requests API. The number is `iid`. It is a fork when `source_project_id` and `target_project_id` are different | Yes |
| `pull_commits` | `GET /merge_requests/:iid/commits`. The example in the docs has the newest first, so the class must turn the list | Not sure of the order |
| `pull_files` | `GET /merge_requests/:iid/diffs`, without the blob sha. Read it from `tree` | Yes |
| `pull_comments`, `comment` | The notes API. Leave out the notes that GitLab writes itself | Yes |
| `request_reviewers` | `reviewer_ids`, so the class must find the number of each login. The free version takes one reviewer | Yes |
| `Permissions.user`, `collaborators` | `GET /members/all/:user_id` and `GET /members/all`, with `access_level`. 50 (Owner) and 40 (Maintainer) give `admin`, because they manage the members. 30 (Developer) gives `curator`. The others give nothing | Yes for the levels. What they give here is a choice |
| `Permissions.host` | The ready GitLab provider of Keycloak works only with gitlab.com. `gitlab.epfl.ch` needs the generic OIDC one, where `sub` is the number of the user | Not tested |
| `LfsStore` | GitLab is an LFS server with HTTP Basic. If the project uses another LFS server, like eesd, LFS must be off in GitLab. Else GitLab refuses the push, because it does not have the objects | Not tested. From the source |
| The token | A project access token. It lives 365 days at most by default, so someone must renew it | Yes |
| The refresh job | A job on each push to the base branch, with `when: delayed` and `start_in: 10 minutes`, so the wait uses no runner. `workflow:auto_cancel` stops the old run. A push with `CI_JOB_TOKEN` starts no pipeline, so it needs the project token | Yes for the delay and for `CI_JOB_TOKEN`. Not sure that a new push cancels a delayed job, or that a project token starts the pipeline |
| The job for the ids | A job in the merge request pipeline, with `CI_MERGE_REQUEST_IID` as number. "Pipelines must succeed" makes it required | Yes |

Why `POST /repository/commits` does not fit:

- It has no check on the head of the branch, only on each file
  (`last_commit_id`). So an edit can be lost with no 409.
- It takes the content of each file, not a blob sha. All the files go in one
  JSON, so the memory grows with the upload.
- If LFS is on, GitLab makes the pointer itself for a new file. A pointer
  that we send becomes a pointer to a pointer.

A `git push` has none of these problems: a clone with no file content, one
commit made with `git commit-tree`, and a push without force. Git refuses it
when the branch moved, and this is `BranchMoved`. This was tested on
2026-12-16 between two local repositories: a merge commit that also renames a
photo of 5 MB, and the clone stayed under 200 KB. The backend then needs
`git` in its image.

Two more differences for the builder of this class:

- GitLab runs a line that starts with `/` in a description or a comment
  (`/merge`, `/assign`). So a text from a stranger must never start a line.
  `sinks.py` already puts `- ` or `> ` before it. Keep this rule, and do the
  same for the `notes` of `prepare`.
- GitLab can also remove the approvals when a commit is added (paid
  versions).

The protocol fits, with three changes that this note already has: `fork` in
`PullInfo`, the order of `pull_commits`, and `BranchExists`.

## 1. Sign-in options

Status: after the [Keycloak test](#the-keycloak-test). Not in 0.10.0.

Recommendation: GitHub, and e-mail with a password. Ask OPS to add ORCID.
No e-mail code in 1.0.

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
This cost is too high for 1.0.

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
projects. AREMA has this today, and the wiki asks for it for each app, so
the team accepted the risk. It stays a risk: one stolen secret is enough.
The fine-grained admin permissions of Keycloak 26.2 can limit a service
account to the roles of one client. This is a question for OPS.

The `github_login` mapper of the [sign-in study](sign-in-keycloak.md) is
not necessary anymore. The backend reads the link itself.

## 2. Linked accounts

Status: after the [Keycloak test](#the-keycloak-test). Not in 0.10.0.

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
  login on the day of the sign-in. The library keeps the number, and gives
  it to `Permissions.user`. The GitHub class asks for the login of this
  number (`GET /user/{account_id}`), then reads the permission of this
  login. So a renamed account works with no new sign-in. If another person
  takes the old login, they get nothing.
- For ORCID, `userId` is the iD.

Only one link can give a role: the one of the git host. `Permissions.host`
has its alias in Keycloak, `github` today.

### Verified e-mails

Keycloak keeps one address per account, with `email_verified`. Several
addresses per account (resslab-hub #402) are not possible. The library
counts the address only when `email_verified` is true.

This is a loss for resslab-hub: today, a person who signs in with a Gmail
address can add their EPFL address and become a contributor. In 1.0, they
change the address of the account in Keycloak, or an admin sets their role.

### How the backend reads the token

`enacit4r-auth` reads it. The next part says what must change there.

### What goes in `enacit4r-auth`

Decided, with the yes of Yannick: the account code goes in `enacit4r-auth`.
This library keeps the role rule and the routes. So AREMA can use the
accounts too, and nobody writes the Keycloak calls twice.

Version 0.8.0 has three problems to fix first:

| Problem in 0.8.0 | Fix |
| ---------------- | --- |
| `decode_token` asks Keycloak for the public key at each request, and blocks the event loop. The calls of `KeycloakAdminService` block it too | Keep the key in memory. Read it again when a signature is wrong, once a minute at most. Use the async calls of python-keycloak (`a_...`) |
| Nothing looks at the claim `azp`, so a token of another project of the same `realm` passes | `KeycloakService(clients=[...])` refuses a token for another client. With no `clients`, it works as today |
| `User` and `AppUser` need a first name and a last name, and a GitHub account can have none | The names can be empty |

Then these functions go there. The first one exists, the others are new
methods of `KeycloakAdminService`:

| Function | What it does | Used by |
| -------- | ------------ | ------- |
| `KeycloakService.get_payload(required)` | The claims of a good token | `KeycloakAccounts.account` |
| `get_members(roles)` | The users who have one of these client roles, each with its roles. One call per role, not one per user, with all the pages | `members` |
| `get_identities(user_id)` | The linked accounts, from `federated-identity` | `identities` |
| `add_role(user_id, role)`, `remove_role(user_id, role)` | One client role, and the others stay. `update_user` of today writes the full list | `join`, `set_role`, `set_blocked` |
| `invite(email, roles, *, redirect_uri, lifespan)` | Finds or creates the user, gives the roles, sends the mail. Tells if a mail was sent | `invite` |

What stays here, in `keycloak.py`, is small: `KeycloakAccounts` turns the
users of `enacit4r-auth` into `Account`, and it is the `Directory`. It knows
what the five role names mean. `enacit4r-auth` does not know them.

This library then asks for `enacit4r-auth` 0.9.0, the first version with the
fixes and these functions. It does not exist yet. Nothing breaks for AREMA,
because each new argument is optional. 0.10.0 of this library does not need
it.

## 3. Roles

Status: after the [Keycloak test](#the-keycloak-test). Not in 0.10.0.

Recommendation: keep the strongest source, block with a client role, store
no computed role, and drop `ADMIN_EMAILS`.

### The rule

1. The role of an account is the strongest of its sources.
2. If no source gives a role, a signed-in account is `viewer`.
3. If the account is blocked, it has no role. This wins over each source.
4. The answer has the role and each source with what it gives.

| Source     | Gives                                                   | Read from                                            |
| ---------- | ------------------------------------------------------- | ---------------------------------------------------- |
| `app`      | `contributor`, `curator` or `admin`, set by an admin    | The client roles in the token                        |
| `host`     | `admin` or `curator`. On GitHub: `admin` for admin, `curator` for write and maintain | The permission of the linked account on the data repository |
| `academic` | `contributor`                                           | The domain of the address                            |

The sources `app` and `academic` count only with a verified address. An
admin gives a role to the person who owns the address, so the account must
prove it.

The source is named `host` and not `github`, because the git host can
change. The class of the host turns its own words into `admin` or `curator`,
so the rule never sees them. Below, "GitHub" is the host of today.

Nothing in the app lowers what GitHub gives. There is no "Automatic" value
like in resslab-hub: no app role means automatic.

### Where each thing lives

| Thing                | Where                                                    | Why                                                        |
| -------------------- | -------------------------------------------------------- | ---------------------------------------------------------- |
| Role set in the app  | Client role `contributor`, `curator` or `admin`          | One of the three at most. The library removes the others   |
| Member of the project | Client role `viewer`                                    | Keycloak can't list the users of one client in a shared `realm`. This role is the list. It gives no right |
| Blocked              | Client role `blocked`                                    | `enabled=false` blocks the person in the full `realm`, so in AREMA too |
| Computed role        | Nowhere, computed at each request                        | If it is written to Keycloak, nobody knows who chose it, and it is wrong after a change on GitHub |

`POST /account` writes the `viewer` role (the join). The frontend calls it
after each sign-in. It writes no other role, and does nothing for a member.
`GET /account` only reads.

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

An old value is not silent. `Access.stale` is true, so the page can say it,
and the library writes one log line (warning) when it starts to serve an old
value.

The docs (`sign-in.md`) must give the longest delay of a block, when the
Keycloak test gives the life of a token. They also explain how to test
"Trust email", because the library can't see this switch.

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
| A person with an academic address abuses the form | An admin blocks the account. The block wins over the academic source | Yes. A second academic address makes a second account. The rate limit, `max_open` and the limit per account still hold |
| The first admin of a new project | An admin of the data repository signs in with GitHub and is admin at once | Yes |
| An admin with no GitHub account | Another admin sets `admin` in the app. If there is no other admin, OPS gives the client role `admin` in the Keycloak console | Yes |
| A curator from the app who can't merge on GitHub | They see the queue, and they read and edit each contribution, because the App writes the commit. They can't approve or merge. `Access.host_permission` says it, so the page can show it | Yes. Merge from the app is not in 1.0 |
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

Status: after the [Keycloak test](#the-keycloak-test). Not in 0.10.0.

Recommendation: invitations come with the accounts, kept in Keycloak. Access
requests stay in the project.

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

## The Keycloak test

`feat/keycloak-accounts` starts after this test, and after `enacit4r-auth`
0.9.0. The test takes one or two days, on a dev client of the `realm` `external`. "Verify email", "Trust email",
the sync mode and the ORCID provider are for the full `realm`, and AREMA
uses it. So OPS reads the current values, and each change is first tried on
a local Keycloak of the same version.

| Not sure | How to check it | If the answer is no |
| -------- | --------------- | ------------------- |
| The version is 26.3 or later | Ask OPS, the admin console shows it | Before 26.3, there is no `idp_link`. People link on the account page only. Before 26.2, there are no fine-grained permissions v2 |
| An access token lives 5 minutes | Sign in on the dev client and read `exp - iat` in the token | Over 15 minutes, a block takes too long. Then `Roles` reads the block from Keycloak, kept for 60 seconds |
| People see the page "Linked accounts" | Open `/realms/external/account` with a normal account, not an admin | `idp_link` still makes the link. To remove one, the library needs one more route, `DELETE /account/links/{provider}` |
| `idp_link:github` works with keycloak-js | Link a GitHub account from a test page, then read `federated-identity` with the service account | People link on the account page. If this page is hidden too, only a person who signs in with GitHub has the `host` source |
| ORCID works as a generic provider | On the local Keycloak, with a client of the ORCID sandbox: sign in, and make sure that `userId` is the iD | ORCID is not a way in. The iD stays a field of the form |
| Fine-grained permissions limit the service account to one client | Give it only the roles of the dev client. Then try to reset a password and to give a role of another client. The two must answer 403 | `manage-users` stays, because the team accepted this risk |
| "Verify email" is on | Register with an address and don't open the mail. Keycloak must not let you in | The rule still holds, because a role needs a verified address. The app must show "prove your address" and have the mail sent again |
| "Trust email" is off on GitHub and Google | Sign in with a new GitHub account. `email_verified` must be false until you open the mail of Keycloak | If OPS can't turn it off, the project gives no `is_academic`. An admin gives `contributor` by hand |
| The sync mode is not `force` | Change the address in Keycloak, sign in again with GitHub, and read the address | A GitHub sign-in changes the address, and the role can change with it. The library can't fix this, so ask OPS again |
| The mail of an invitation arrives, and proves the address | Call `execute-actions-email` on a test account | No `POST /admin/invitations`. The person signs in first, then an admin gives the role |

The result goes in this note, with the date, before the branch starts.

## 5. The pull request

This is 0.10.0. Recommendation: the project gives one function, `prepare`,
that makes the final files. The sink writes them in one pull request, and
the refresh keeps the open ones mergeable. Nothing is stored outside of git.

### `prepare`, the function of the project

```python
async def prepare(bundle: Bundle, base: Base, taken: Taken) -> Changes: ...
```

The sink calls it after the validator, and before it writes anything.

| Argument | What it is |
| -------- | ---------- |
| `bundle` | The upload. The files stay on the disk. `source(bundle, path)` gives a path and not the bytes |
| `base`   | The base branch at one commit: `base.paths` (each path with its blob sha), `base.tables` (the list of the tables) and `await base.read(path)`. No checkout |
| `taken`  | The ids in use: in the base tables, in each open contribution, and in this one when it is an edit |

It gives back a `Changes`:

- `files`: path in the repository, to content. A content is `bytes` for a
  table, or a `Path` for a photo. The sink reads one file at a time, so the
  135 MB of photos of eesd are never in memory together.
- `deletions`: paths to remove. Empty for a contribution.
- `notes`: lines for the body of the pull request, for example "the
  Reference X has no citation yet".

If the data is not good, `prepare` raises `IngestError` with its issues. The
sink turns it into `Refused`, and the router answers 422. Any other error is
a 502.

The default is `merge_tables`. It uses `base.tables`, and it fits
resslab-hub:

- If a file of the bundle is at the path of a table, its rows go at the end
  of the table of the base branch.
- Each other file goes in the repository at its own path.
- A bundle must hold one table at least.

For eesd, `prepare` is the ingest of `mmw-data`: it gives the numbers,
renames the files, and adds the rows of the References CSV.

After `prepare`, the sink refuses with `Refused`, and writes nothing, when:

- An id is in the base table or in an open contribution, or appears twice.
- A column is not in the table.
- A file that is not a table already exists on the base branch.
- A path is [protected](#the-paths-that-the-sink-never-writes).

If `prepare` changes a row of the base, this is a bug of the project. The
sink raises an error, and the router answers 502.

### The list of the tables

The backend, the refresh and `check-ids` need the same list of tables, also
when the project has its own `prepare`. If two lists differ, for example on
`header_rows`, the refresh merges in another way than the backend, with no
error.

Recommendation: one file, `.contrib.toml`, at the root of the data
repository. Nobody else has a list, not the code of the backend and not a
workflow.

```toml
[[tables]]
path = "data/ModernMasonryDatabase_EIA_Database.csv"
id_column = "N_id"
header_rows = 4

[[tables]]
path = "data/01_references/ModernMasonryDatabase_EIA_References.csv"
id_column = "Nref"
```

- The keys are the fields of `TableMerge`.
- The library reads it with `Repo`, at the commit that it works on. The file
  is next to the tables, so one commit can add a header row and change
  `header_rows`. The backend needs no restart.
- `submit`, the refresh and `check-ids` take the file of the head of the base
  branch. The edit and the read of a contribution take the one of the merge
  base. A pull request can't change its own check.
- A contribution that is older than the file has no `.contrib.toml` in its
  merge base. Then the library takes the one of the head of the base branch.
- It fails loud. These give a `TableError` that names the problem: no file,
  an unknown key, the same path twice, a table that is not on the base
  branch. The backend answers 502 and logs it. The commands exit with 1. The
  refresh runs after each merge, so a bad file gives a red run soon after it
  is merged.
- The name starts with a dot, so a contribution can never change it.
- A project with several base branches has the file on each one.

The other way is to keep two lists, with a check that compares them. It finds
the error late, and someone must change two repositories at the same time.

### The paths that the sink never writes

A file of a stranger goes at its real path, on a branch of the data
repository itself and not of a fork. So the workflows of this pull request
can read the secrets of the repository. If a stranger can write a workflow,
or a script that a workflow runs, they can take these secrets.

So the sink refuses a path in two cases:

1. A part of the path starts with a dot. This covers `.github/`,
   `.gitattributes`, `.gitmodules`, `.lfsconfig`, `.gitlab-ci.yml` and
   `.contrib.toml`, in each folder. It is always on.
2. The path matches `protected`, the patterns of the project. They work like
   the ones of `allow`, but upper and lower case are the same.

```python
sink = PullRequestSink(repo, base="main", protected=["tools/*", "Makefile"])
```

The sink looks at what `prepare` gives, in `files` and in `deletions`. So the
rule also holds when `prepare` makes a path from the name of an upload. It
runs in `submit`, `update` and `propose`, and raises `Refused` with one issue
per path. These paths also pass the check of `read_upload` (no `..`, no
absolute path).

`propose` follows the same rule. The project runs it, but the number and the
reason can come from a form, and a withdrawal never needs these files. To
change a workflow or `.contrib.toml`, a person opens a normal pull request.

GitHub alone is not enough. This is what it does when the App does not have
the permission "Workflows" (from the docs, not tested):

| Path | GitHub | The risk |
| ---- | ------ | -------- |
| `.github/workflows/` | Refuses | None |
| `.github/actions/`, `.github/CODEOWNERS` | Accepts | A workflow can run the action. The reviewers change |
| `.gitattributes` | Accepts | `linguist-generated` hides the diff of a table from the curator. A photo can leave LFS |
| `.gitmodules`, `.lfsconfig` | Accepts | A job can fetch files from another server |
| A script that the CI runs | Accepts | The script runs with the secrets of the job |

The sink also refuses a file that already exists, so nobody can replace a
script. But a new file can be enough: `make` reads `makefile` before
`Makefile`, and `pytest` loads each `conftest.py`. So `protected` must name
each folder with code, and the files of this kind at the root. For eesd, this
is `tools/*` and `Makefile`.

Three rules for the project, in the docs of the library:

- Never give the permission "Workflows" to the App.
- Keep `allow` narrow. `*.csv` matches a CSV in each folder, `data/*.csv`
  only the ones in `data/` and below. With the default `prepare`, it is the
  list of the paths that a stranger can write.
- A job that runs on `pull_request` gets `permissions: contents: read`, and
  no secret that it does not need. Never use `pull_request_target`.

### How the library reads `base` and `taken`

`base` is one commit, so the project never sees a mix of two versions. The
library reads the list of the paths in one call. GitHub cuts this list over
100,000 files or 7 MB. Then the GitHub class raises an error.

For `taken`, the sink does this, in this order:

1. List the open pull requests with the branch prefix, on the same base
   branch and not from a fork.
2. Read the head of the base branch. This comes after step 1. In the other
   order, a contribution that is merged between the two is in no list, and
   its number is given again.
3. For each open contribution, read its rows. They are kept in memory with
   the head sha as key, so the next call only reads what changed.

`submit` and `update` hold one lock from step 1 to the end. So two uploads
never get the same number from the same process. The sink also counts the
pull requests that it opened in the last 60 seconds, because the list of
GitHub can be late (not tested).

### Several header rows

`TableMerge` gets `header_rows`, 1 by default. eesd gives 4. The names of
the columns are in the last header row.

Two facts of the Database CSV of eesd change `merge_rows`:

- Ten column names appear twice, for example `Vbil+ [kN]`. So when the two
  files have the same header rows, the cells go by position. When they
  don't, the cells go by name, and a name that appears twice is refused.
- The file has a BOM, and 0.9.0 removes it. From 0.10.0, `merge_rows` keeps
  the bytes of the old rows and only adds lines. The diff of the pull
  request then shows only the new rows.

### Ids that are a counter

This is for a project like eesd (`N_id`), where the contributor does not
give the id. The four rules:

1. The next number is above each number of the base table and of each open
   contribution: `next_number(taken.ids(path))`.
2. The number never changes after. On an edit, `taken.own` has the rows that
   this contribution already has. The browser sends the `N_id` back in the
   row. `prepare` keeps it only if it is in `taken.own`, so nobody can
   choose a number.
3. A closed contribution can leave a hole. Nothing fills it, unless it was
   the last number.
4. A CI job in the data repository refuses a number that is used twice. It
   runs a command of the library, `python -m enacit4r_contrib.ids`. On
   GitHub, the action `check-ids/` calls it.

The lock covers one process. Two replicas of the backend can give the same
number to two pull requests. So run one replica. If it still happens:

- `check-ids` compares the pull request with the base table and with the
  open contributions that have a smaller pull request number. So only the
  younger one is red, and the older one keeps its numbers.
- The project makes the check required on the base branch. Then nobody can
  merge the younger one.
- To repair it, the owner or a curator opens the edit page and saves again.
  `taken.own` leaves out a number that the base or an older contribution
  has, so `prepare` gives a new one and renames the files.
- In a project with no edit page, a curator closes the younger one, and the
  contributor sends it again.

This is the only case where a number changes, and this data was never
merged.

`Nref`, in the References CSV of eesd, is a counter too and follows the same
rules. One more thing for eesd: two open contributions can add the same
`Reference ID` with two numbers. `taken.open` has the rows, so `prepare` can
add a note for the curator.

### `Plan`, without a checkout

`ingest.py` stays. Today `Plan` takes paths on the disk, and `apply()`
writes them. In 0.10.0 it takes paths in the repository and writes nothing:

```python
plan = Plan()
plan.create("data/07_fig_setup/fig_setup_0251.jpg", source(bundle, photo))
plan.append("data/ModernMasonryDatabase_EIA_Database.csv", rows)
return await plan.changes(base)
```

`changes(base)` runs all the checks of today, with `base.paths` in place of
the disk. It raises `IngestError` with each problem, or it gives the
`Changes` for the sink. `append`, `rewrite_rows`, `delete` and `create`
stay. These go away, because there is no folder anymore: `apply`, `check`,
`remove`, `read_folder` and `run`.

For the tests of a project, and to try it on a laptop, `FolderBase(folder)`
is a `Base` on a checkout. `FolderBase.write(changes)` writes the files.

### A withdrawal

A withdrawal opens a pull request too. `PullRequestSink.propose` takes a
function that gives a `Changes`:

```python
async def make(base: Base, taken: Taken) -> Changes:
    return await withdraw([251], base)  # of mmw-data, it makes a Plan


await sink.propose("withdraw/251", make, title="Withdraw N_id 251", body=reason)
```

- `Plan.rewrite_rows` leaves the placeholder row, so the number stays taken.
  `Plan.delete` removes the files.
- `propose` can change rows of the base and delete files. `submit` can't.
  The protected paths are the same for the two.
- The branch starts with `withdraw/`, not `contrib/`. So it is not in the
  queue, it does not count in `max_open`, and nobody can edit it in the app.
  The refresh takes care of it.
- If the branch exists, the host class raises `BranchExists` and `propose`
  refuses, because the same withdrawal is already open.

In eesd, the workflow "Withdraw" stays. It runs a command of `mmw-data` that
calls `propose`, in place of a push to the base branch. It uses the token of
the GitHub App, like the workflow of the refresh.

### The refresh of the open contributions

Each contribution adds its rows at the end of the same file. So after a
merge, git sees a conflict on all the others. A `merge=union` line in
`.gitattributes` changes nothing on GitHub.

`refresh_one` in `refresh.py` repairs one of them. `refresh_all` calls it for
each open one, the oldest first. The pull request must have a prefix of the
library (`contrib/` or `withdraw/`). The steps:

1. Compare three versions of each file: the merge base (the last commit that
   the two branches have in common), the head of the branch, and the head of
   the base branch.
2. If the base branch did not change a file of this pull request, do
   nothing. There is no conflict.
3. Make the merge commit with `Repo.merge_commit`. Its tree is the tree of the
   base branch, with the files of the contribution added. Each table is the
   table of the base branch, with the changes of the contribution. The
   parents are the head of the branch, then the head of the base branch.
4. Move the branch, never with force. If someone edited it at the same
   time, start again from the new head, three times at most.

The commit has a trailer `Refreshed-from: <old head>`. The added rows go
after the rows of the base branch. So the rows are in the order of the
merges, not of the numbers.

Rows are compared by id, not by line:

| In the contribution | On the base branch | Result |
| ------------------- | ------------------ | ------ |
| New row             | No row with this id | The row goes at the end |
| New row             | The same id exists | Conflict |
| Changed or removed row (a withdrawal) | The row did not change | The change stays |
| Changed or removed row | The same change | Nothing to do |
| Changed or removed row | Another change  | Conflict |
| A file that is not a table | The same path, with another content | Conflict |
| Any change          | Other header rows, or another entry for this table in `.contrib.toml` | Conflict |

On a conflict, the library writes nothing on the branch. It adds one comment
on the pull request with the ids and the files. It does not write the same
comment twice. The library can't guess the good value, so the owner or a
curator edits the contribution, or a curator closes it.

### When the refresh runs

There are two speeds:

| Speed | For | Who starts it | When |
| ----- | --- | ------------- | ---- |
| On demand | One contribution, the one that the curator reads or merges | The review page, with `POST /contributions/{number}/refresh`. With no review page, the curator starts the workflow "Refresh" by hand, with the number | At once |
| In the background | All the others | The workflow, at each push to the base branch | 10 minutes after the last merge |

On demand:

- The review page calls the route when a curator opens a contribution. It
  also has a button, for a merge that came in between. The backend already
  has the token of the App, so this needs no workflow.
- Only a curator can call the route. The owner does not need it, because an
  edit works with a conflict too.
- eesd has no review page in 0.10.0. The curator opens the tab "Actions",
  chooses "Refresh" and types the number of the pull request.
- The new commit starts the CI. If a check is required, the merge waits for
  it. So refresh first, read during the CI, then approve and merge.

In the background:

- The workflow waits 10 minutes, then calls `refresh_all`. A new merge
  cancels the run that waits, and the delay starts again. So ten merges in a
  row make one pass.
- A cancel in the middle is safe. A contribution changes in one step, when
  its branch moves. Before this step nobody sees the new commit, and after it
  the contribution is done. The next pass reads all of them again and does
  the rest.
- Two refreshes of the same contribution at the same time are safe too. The
  branch never moves with force. So the second one starts again, and finds
  nothing to do.
- If there is a merge every 9 minutes all day, the pass waits until the
  evening. This is fine, because the curator has the other speed.

The limit: during the delay, GitHub shows the other contributions as in
conflict.

- This is normal, and nobody has to repair it. The docs and the review page
  must say it.
- The "Update branch" button of GitHub does not help. It is not there when
  there is a conflict, and its API call answers 422 (tested by guilbep on
  2026-12-15).
- GitHub runs no `pull_request` workflow on a pull request with a conflict.
  So an edit during the delay gets its CI after the refresh.

What an open editor sees: the refresh moves the branch, so the next save has
an old `head_sha` and gets 409. The body says why:

```json
{ "detail": "...", "reason": "refreshed", "head_sha": "9f2c..." }
```

- `refreshed`: each commit since `head_sha` has a `Refreshed-from` trailer.
  The rows of the person did not change. The page keeps what they typed,
  takes the new `head_sha` and sends again, without a question.
- `edited`: someone changed the contribution. The page says it, and the
  person must load it again.

### The workflow of the refresh

The functions use only the protocol `Repo`. A command calls them, and names
the class of the host:

```sh
python -m enacit4r_contrib.refresh \
  --host enacit4r_contrib.github:GitHubRepo \
  --repo EPFL-ENAC/my-data --base main --number 42
```

Without `--number`, it refreshes all of them. The token is in
`CONTRIB_TOKEN`. The exit code is 0 when each pull request was read, also
with a conflict, and 1 when the host or `.contrib.toml` failed.

The action `refresh/` only installs the library and runs this command. A
GitLab CI job can run the same one. On GitHub, the data repository adds one
workflow:

```yaml
name: Refresh
on:
  push:
    branches: [main]
  workflow_dispatch:
    inputs:
      number:
        description: The pull request to refresh now. Empty for all
        type: number
concurrency:
  group: refresh-${{ github.ref_name }}-${{ inputs.number || 'all' }}
  cancel-in-progress: true
permissions: {}
jobs:
  refresh:
    runs-on: ubuntu-latest
    environment: refresh
    steps:
      - name: Wait for other merges
        if: github.event_name == 'push'
        run: sleep 600
      - uses: actions/create-github-app-token@v3
        id: app
        with:
          client-id: ${{ vars.CONTRIB_APP_CLIENT_ID }}
          private-key: ${{ secrets.CONTRIB_APP_PRIVATE_KEY }}
      - uses: EPFL-ENAC/enacit4r-contrib/refresh@0.10.0
        with:
          token: ${{ steps.app.outputs.token }}
          base: ${{ github.ref_name }}
          number: ${{ inputs.number }}
```

The number is in the group. So a run by hand for one contribution does not
cancel the pass that waits, and the pass does not cancel it.

Two ways to wait:

| Way | Does it work? | Cost |
| --- | ------------- | ---- |
| A step with `sleep` | Yes. A cancel stops it in some seconds | The minutes of the runner |
| The wait timer of the environment | Not for all. On the Free, Pro and Team plans, it is only for public repositories. It also delays the run by hand. Not sure that a new push cancels a run that waits | None |

Recommendation: the step. A public repository, like the one of eesd, pays
nothing for it. In a private one, a Linux minute costs $0.006. Only one run
waits at a time, so a session of one hour costs about 75 minutes, less than
50 cents.

The delay is 10 minutes by default, and the project changes it in its
workflow. A pass over 25 contributions is 75 requests that write. With 10
minutes there are 6 passes per hour at most, so 450 requests, and GitHub
allows about 500. With 5 minutes, a merge every 6 minutes goes over.

The token:

- It is a token of the GitHub App, the same App as the backend. The App
  needs "Contents" and "Pull requests" in write.
- With the default token of the workflow, the CI of the new commit waits for
  a click on "Approve workflows to run".
- The private key is in an environment `refresh` of the data repository,
  open to the base branches only. Without this, a workflow on any branch can
  read the key.

### The cost of the refresh

Each refresh is one commit, one CI run and three requests that write. A
contribution that is up to date costs nothing. With 25 open contributions:

| What the curator does | A pass at each merge, with no delay | Two speeds |
| --------------------- | ----------------------------------- | ---------- |
| Merges the 25, some minutes apart | 300 commits and CI runs | 24 |
| Merges 10 of them, some minutes apart | 195 | 24: 9 on demand, then one pass for the last 15 |
| Merges the 25, more than 12 minutes apart | 300 | 300, but over 5 hours |

- Opening a contribution during the delay, without a merge, can add one
  commit.
- In one hour, the worst case is 450 requests that write, for the passes
  alone. Without the delay, 7 merges in one hour reach the limit of 500.
- If GitHub still stops the action, the run is red. The next push or a run by
  hand does the rest.
- Put a `concurrency` group with `cancel-in-progress: true` on the CI of the
  pull requests. Then a new refresh stops the old run.
- A refresh keeps the approvals, also when a ruleset dismisses the old
  approvals at each push (tested on 2026-12-21).

### What is tested, and what to test before step (c)

Tested:

- By guilbep, on a private repository with one CSV and four pull requests:
  the conflict, the merge commit with the Git Data API, the diff that shows
  only the rows of the contribution, and a workflow on each push.
- On 2026-12-16, with a small script on the real Database CSV and a local
  git: the merge by id with four header rows, a withdrawal next to new rows,
  a conflict on a same id and on a same row, and the merge commit.
- On 2026-12-21, by Pierre, on the public repository
  [pierreleripoll/contrib-refresh-test](https://github.com/pierreleripoll/contrib-refresh-test):
  the five tests below. The test App has only Contents and Pull requests in
  write, and Metadata in read. Its script makes the same calls as the
  library: a tree, a commit, then the branch moves with no force.

The tests before [step (c)](#work-split) all pass:

1. A push with the token of the GitHub App. The App added a commit on the
   branch of its pull request, and the CI (`pull_request`) ran with no click.
   The merge commit of a refresh also started the CI with no click.
2. A refresh when the base branch has a changed workflow file. A person
   changed `.github/workflows/ci.yml` on `main`. Then the App made the merge
   commit (two parents, `Refreshed-from`) and moved the branch. GitHub
   accepted it, and did not ask for the permission "Workflows". The branch
   now had the new workflow file, and the CI ran with it.
3. The delay, with a wait of 2 minutes in place of 10. A second push
   cancelled the run that waited, in about 15 seconds. A run by hand with a
   number ran at once. It cancelled nothing, and nothing cancelled it.
4. The approvals after a refresh. A curator approved two pull requests,
   merged the first one, then the App refreshed the second one. The second
   one stayed approved, with and without the rule "Dismiss stale pull
   request approvals when new commits are pushed" of a ruleset. With the
   rule on, GitHub moved the approval to the merge commit. So GitHub does
   not see a merge of the base branch as a new change to review.
5. The limits of GitHub with 25 open contributions. The App opened 25 pull
   requests, then one pass refreshed the 25: 75 requests that write, in 101
   seconds. There was no 403, no 429 and no secondary rate limit, and 4728
   requests of 5000 were left in the hour. The 25 CI runs passed in less
   than 2 minutes.

Not tested: an App of the organization, a private data repository, and the
action `refresh/` itself. Step (c) runs the action on the test repository.

### Edit an open contribution

`PullRequestSink.update` adds a commit on the same pull request.

1. Read the pull request. Refuse it if it is closed, if it comes from a
   fork, or if its branch does not start with `branch_prefix`.
2. Make sure that the person is the owner or a curator.
3. Compare `head_sha` with the head of the branch. If it is different, raise
   `BranchMoved`. The router answers 409.
4. Take the files to keep from the branch (see below). Run the caps and the
   validator on the full bundle.
5. Call `prepare`. Here `base` is the merge base and not the head of the
   base branch. Else the rows of other people are in the diff. So an edit
   also works when GitHub shows a conflict. `taken.base`
   has the ids of the head of the base branch, so a new id can't be one that
   was merged since.
6. Commit the result with `commit_on_branch`. It raises `BranchMoved` too,
   if the branch moves during the work. The files that the pull request
   added and that `prepare` does not give anymore are deleted.
7. Write the new list of files and warnings in the body of the pull request.
   A marker line separates it from the part on the contributor, which stays.

The new commit repeats the trailers of the first commit. If the editor is
not the owner, it has one more: `Edited-by: Name <address>`.

If someone changed rows of the base table by hand on the branch, the edit is
refused with 422. The person must finish this one on the git host.

### Photos and Git LFS

The browser sends only what changed. `PUT` takes a field `keep`, the list of
the files that stay:

```json
{ "07_fig_setup/W1.jpg": "data/07_fig_setup/fig_setup_0251.jpg" }
```

On the left, the path in the upload. On the right, the path in the pull
request, as the read route gives it. The two are different in eesd, because
the ingest renames the files. In resslab-hub they are the same.

- A kept file must be one that this pull request adds. The left path must
  pass `allow`. Else the answer is 422.
- The library puts in the bundle what git holds. For a photo in LFS, this is
  the pointer (a small text file that names the real file). So the validator
  of the project must accept a pointer for a kept file.
- `source(bundle, path)` gives a `Blob`, the sha that git already has. The
  sink writes this sha under the new name. Nothing is sent again, to GitHub
  or to the LFS server.
- A file that is not in `files` and not in `keep` leaves the pull request.
  This is how a person removes a photo. So the page must send back each path
  that the read route gave, also the web versions of a photo.

`GET /contributions/{number}/files/{path}` gives the photo, not the pointer.
If the file is a pointer, the library asks the LFS server for the object
(operation `download` of the batch API) and streams it. Nobody tested that
the LFS client of eesd can also read (not sure).

The file comes from a stranger, and the browser opens it on the domain of
the app. So the route sends `X-Content-Type-Options: nosniff` and
`Content-Security-Policy: sandbox`. Only JPEG, PNG and WebP open in the
page. The others are a download.

### Read a contribution back

`read_contribution` reads a contribution from the pull request:

- The rows: the rows of the head table with an id that is not in the table
  of the merge base. After a refresh, the merge base is the new head of the
  base branch, so this stays right.
- The files: what the pull request adds, outside of the tables.
- The submitter: the trailers.

resslab-hub compares with the current base branch. Then, if a row leaves the
base branch after the start of the contribution, the page shows this row as
new.

A contribution adds rows. It does not change the rows of other people. But
someone with write access can push such a change on the branch. So
`AddedRows.changed` lists the ids of the base rows that the branch changes
or removes. The review page must show them as a warning.

### Who the person is, with no sign-in in the library

0.10.0 has no accounts. The project gives the identity, with the argument
`identity` that exists today. It is a FastAPI dependency. It now gives a
`Person`, or None for a visitor:

```python
Person(id="4f1c...", name="Ada Lovelace", email="ada@epfl.ch", curator=False)
```

- `id` is the stable id of the account in the project. In resslab-hub, the
  random id of the user. It can't be an address, because it is public.
- `email` must be an address that the project verified.
- `contributor` and `curator` say what the person can do. The project
  decides, with its own roles.
- `fields` has the other verified values of the form, for example the
  institution.

| Action                | Who                                              |
| --------------------- | ------------------------------------------------ |
| Send a contribution   | A `Person` with `contributor`. With no `identity`, each visitor, as today |
| See the queue         | `curator`                                        |
| Read one contribution | Its owner, or a `curator`                        |
| Edit one contribution | Its owner with `contributor`, or a `curator`     |

Without `identity`, the edit route and the read routes don't exist. eesd can
take 0.10.0 like this, with no sign-in. It gets the ingest before the pull
request, the refresh and the withdrawal.

The owner key is a new trailer, next to `Submitted-by`:

```text
Submitted-by: Ada Lovelace <ada@epfl.ch>
Submitter-id: 4f1c2d9e-...
```

- The id is `Person.id`. The sink writes the trailer at `submit`. With no
  `identity`, there is no id and no trailer.
- The owner is the `Submitter-id` of the first commit that has a
  `Submitted-by`. A later commit can't take the contribution.
- A person who loses or changes their address keeps their open
  contributions.
- The branch must be on the data repository itself (`PullInfo.fork` is
  false). In a fork, each person can write the trailer that they want. 0.9.0
  does not look at this.

The contributions that are open before 0.10.0 have no id. For them, the
library compares the address of `Submitted-by` with `Person.email` and
`Person.other_emails`, in lower case. resslab-hub does this today with all the
verified addresses of an account. Nobody writes the old commits again. An
edit does not add the id, so the rule stays the same until the merge.

Later, with the accounts, this id is the Keycloak id. The ids of the project
and of Keycloak are different, and an id that does not match never falls back
to the address. So a project merges or closes its open contributions before
it changes to Keycloak. If some stay, a curator can still edit them.

### Caps

| Cap | Value | Where |
| --- | ----- | ----- |
| Open contributions, all together | 25, as today | `Pipeline(max_open=)`, 429 |
| Open contributions per account | 5. It does not count for a curator | `Pipeline(max_open_per_person=)`, 429 |
| One CSV | 16 MiB and 1,000,000 cells | `Caps`, one issue on the file |
| One photo (JPEG, PNG) | 50 megapixels, read in the header | `Caps`, one issue on the file |
| Issues | 1000 per file, 10,000 in all | `Caps`, then one last issue says that the list is cut |

- The cap per account counts the `Submitter-id` trailers. With no sign-in
  there is no id, and the address in the form is not proved. Then only the
  rate limit and `max_open` hold.
- The other caps come from the Rust backend of eesd. They are in a new
  module, `caps.py`. `Pipeline` runs `check_caps` before the validator. If a
  file is over a cap, the validator does not run, so it never opens this
  file.
- `check_caps` also refuses an uploaded file that is an LFS pointer. Only a
  kept file can be one. Else a stranger passes the photo checks with a text
  file.
- The issue cap cuts the answer. It does not limit the memory of the
  validator, which must stop by itself.
- The cap on the decoded pixels (80 MB) stays in eesd. It depends on the
  program that makes the web versions, and the library does not decode.

### Limits

- A table can't be in Git LFS, because the sink must read it.
- A closed pull request leaves its photos on the LFS server. Nobody removes
  them. It is the same for a photo that an edit replaces, and for a
  withdrawal.
- The uploads to GitHub run one after the other, also when one is slow
  because of LFS.
- The data repository can't have more than 100,000 files.
- The base table can't have the same id twice. The refresh stops with an
  error.

## 6. What stays in the project

- The validators, the rules of the data, and `prepare` when the ids or the
  file names need one.
- `.contrib.toml` in the data repository, and the patterns of `protected`.
- The sign-in and the roles, until the accounts are in the library.
- The frontend: the editor, the review page, the admin page, keycloak-js.
- The web versions of the photos, made in `prepare`. It can write temporary
  files in the folder of the bundle.
- The load into the database after the merge, and the workflow that starts
  it.
- The rules and the checks of the data repository on GitHub.
- The approval and the merge, which stay on GitHub.
- The access requests, and the mails with the text of the project.
- The verification pull requests of resslab-hub, which change a status
  column. They can use `propose`.

## 7. The public API

### The modules

| Module               | Extra      | Release | Job                                        |
| -------------------- | ---------- | ------- | ------------------------------------------ |
| `prepare.py`         | none       | 0.10.0, new | `Base`, `Taken`, `Changes`, `merge_tables` |
| `refresh.py`         | none, the extra of the host for the command | 0.10.0, new | The refresh of one contribution, or of all |
| `ids.py`             | none, the extra of the host for the command | 0.10.0, new | A number that is used twice |
| `command.py`         | none       | 0.10.0, new | What the two commands share: `--host`, `--repo`, `--base`, `--number` |
| `caps.py`            | none       | 0.10.0, new | The size of a CSV, of a photo, of the list of issues |
| `curation.py`        | none       | 0.10.0, new | The routes of the review page          |
| `ingest.py`          | none       | 0.10.0, changed | `Plan` without a checkout          |
| `sinks.py`           | none       | 0.10.0, changed | `prepare`, the protected paths, the edit, `propose` |
| `tables.py`          | none       | 0.10.0, changed | `.contrib.toml`, `header_rows`, `added_rows`, `merge_table` |
| `contributions.py`, `trailers.py` | none | 0.10.0, changed | Read one contribution, the owner |
| `repo.py`, `github.py`, `testing.py` | `github` for `github.py` | 0.10.0, changed | The protocol of the git host: more reads, and the merge commit |
| `pipeline.py`, `api.py`, `bundle.py` | none | 0.10.0, changed | `Person`, the caps, the route of the edit, the kept files |
| `lfs.py`             | `lfs`, also in `github` | 0.10.0, changed | Read an object        |
| `account.py`, `testing_accounts.py` | none | After the test, new | The types of the accounts, and the fakes |
| `keycloak.py`        | `keycloak` | After the test, new | The users of `enacit4r-auth` as `Account` |
| `roles.py`, `admin.py` | none     | After the test, new | The role of an account, and its routes |
| `academic.py`        | `keycloak` | After the test, new | Is this address academic?          |
| `drafts.py`          | none       | Same    | The draft pattern does not change          |

### Wire a project in 0.10.0

```python
from fastapi import Depends, FastAPI

from enacit4r_contrib import Person, Pipeline, contribution_router
from enacit4r_contrib.curation import curation_router
from enacit4r_contrib.github import GitHubRepo
from enacit4r_contrib.sinks import PullRequestSink

repo = GitHubRepo(
    "EPFL-ENAC/my-data",
    app_id=app_id,
    private_key=private_key,
    installation_id=installation_id,
)
sink = PullRequestSink(
    repo,
    base="main",
    prepare=prepare,
    protected=["tools/*", "Makefile"],
    lfs=lfs,
)


async def identity(user=Depends(my_sign_in)) -> Person | None:
    if user is None:
        return None
    return Person(user.id, user.name, user.verified_email, curator=user.is_curator)


app = FastAPI()
app.include_router(
    contribution_router(
        Pipeline(validate, sink),
        allow=["*.csv", "07_fig_setup/*.jpg"],
        identity=identity,
        background=True,
    )
)
app.include_router(curation_router(repo, base="main", identity=identity, lfs=lfs))
```

`GitHubRepo` is the only name of a git host here. The tables are not here,
they are in [`.contrib.toml`](#the-list-of-the-tables). `prepare`,
`protected` and `identity` are optional. Use `background=True` when a project
sends photos, because `submit` can take minutes.

### `repo.py`

```python
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class Blob:
    """A file that the repository already has. Nothing is sent again."""

    sha: str


Source = bytes | Path | Blob


class BranchExists(Exception):
    """`create_branch_commit` found a branch with this name."""


class Repo(Protocol):
    """Only what is new or changed. The reads that were optional in 0.9.0
    (`open_pulls`, `get_pull`, `pull_commits`, `pull_comments`) are now part of
    the protocol. `pull_commits` gives the oldest commit first."""

    async def head(self, branch: str) -> str: ...

    async def merge_base(self, base: str, head: str) -> str:
        """The last commit that the two have in common."""

    async def tree(self, ref: str) -> Mapping[str, str]:
        """Each file path at `ref`, with its blob sha. Raise when the host
        does not give the full list."""

    async def get_blob(self, sha: str) -> bytes: ...

    async def create_branch_commit(
        self,
        branch: str,
        base: str,
        files: Mapping[str, Source],
        message: str,
        *,
        deletions: Sequence[str] = (),
        start: str | None = None,
    ) -> str:
        """start: the commit to build on. None is the head of `base`. Raise
        `BranchExists`."""

    async def merge_commit(
        self,
        branch: str,
        head: str,
        base_sha: str,
        files: Mapping[str, Source],
        message: str,
        *,
        deletions: Sequence[str] = (),
    ) -> str:
        """The tree of `base_sha` with `files`, and the parents `head` then
        `base_sha`. Move `branch` without force. Raise `BranchMoved`."""

    async def comment(self, number: int, body: str) -> None: ...
```

- `PullInfo` gets `fork: bool`. Each host class works it out, so nobody
  compares the name of a repository outside of the class. `number` is the
  number that people see.
- A host class takes `(repo: str, *, token: str)` at least, because the
  commands build it this way.
- `commit_on_branch` takes `Mapping[str, Source]` too.
- `GitHubRepo` reads a `Path` just before it sends it, one at a time. Today
  the sink reads all the files first. Send each tree request when it is
  full, and don't keep all the batches.
- The sink gives `start=base.sha`, so the commit is on the version that
  `prepare` saw.

### `prepare.py`

```python
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from enacit4r_contrib.pipeline import Bundle
from enacit4r_contrib.repo import Source
from enacit4r_contrib.tables import AddedRows, TableMerge


class Base(Protocol):
    """The files of the base branch at one commit."""

    sha: str
    paths: Mapping[str, str]  # path -> blob sha
    tables: Sequence[TableMerge]  # `.contrib.toml` at this commit

    async def read(self, path: str) -> bytes:
        """Raise FileNotFoundError."""


@dataclass(frozen=True)
class Taken:
    """The ids in use. Each key `path` is the path of a table."""

    base: Mapping[str, frozenset[str]]
    open: Mapping[int, Mapping[str, AddedRows]]  # pull request -> path -> rows
    own: Mapping[str, AddedRows] = field(default_factory=dict)  # on an edit

    def ids(self, path: str) -> set[str]:
        """All of them: base, open and own."""


@dataclass(frozen=True)
class Changes:
    files: Mapping[str, Source]
    deletions: Sequence[str] = ()
    notes: Sequence[str] = ()


Prepare = Callable[[Bundle, Base, Taken], Awaitable[Changes]]


async def merge_tables(bundle: Bundle, base: Base, taken: Taken) -> Changes:
    """The default: the rows at the end of the tables, the files as they are."""


class FolderBase:
    """A `Base` on a checkout, for tests. `sha` is empty. The folder has a
    `.contrib.toml` too."""

    def __init__(self, folder: Path) -> None: ...

    def write(self, changes: Changes) -> None: ...
```

`taken.own` leaves out a row with an id that the base or an older open
contribution has. `prepare` runs in the event loop. If it needs a lot of
CPU, it uses `asyncio.to_thread`.

### `ingest.py`

```python
from enacit4r_contrib.ingest import RowChange
from enacit4r_contrib.prepare import Base, Changes
from enacit4r_contrib.repo import Source


class Plan:
    def append(self, path: str, rows: list[list[str]]) -> None: ...

    def rewrite_rows(
        self,
        path: str,
        change: RowChange,
        *,
        header_rows: int = 1,
        expect_match: bool = True,
    ) -> None: ...

    def delete(self, path: str) -> None: ...

    def create(self, path: str, content: Source) -> None: ...

    def note(self, line: str) -> None: ...

    async def changes(self, base: Base) -> Changes:
        """Check all, then give the files. Raise `IngestError`."""
```

`IngestError`, `next_number`, `format_issue` and `rewrite_csv` do not change.
`csv_lines` takes the old bytes in place of a path.

### `tables.py`

```python
from collections.abc import Mapping
from dataclasses import dataclass, field

TABLES_FILE = ".contrib.toml"


@dataclass(frozen=True)
class TableMerge:
    path: str
    id_column: str = "id"
    fill: str = ""
    fixed: Mapping[str, str] = field(default_factory=dict)
    header_rows: int = 1  # the names are in the last one


@dataclass(frozen=True)
class AddedRows:
    header: list[str]  # the names of the columns
    ids: list[str]  # one per row
    rows: list[list[str]]
    changed: list[str]  # ids of base rows that the head changes or removes


class TableConflict(TableError):
    """The two sides changed the same thing. `ids` is empty for the header."""

    ids: list[str]


def read_tables(data: bytes) -> list[TableMerge]:
    """The content of `.contrib.toml`. Raise `TableError` when there is no table,
    an unknown key, or the same path twice."""


def added_rows(head: bytes, base: bytes, table: TableMerge) -> AddedRows: ...


def merge_table(old: bytes, head: bytes, new: bytes, table: TableMerge) -> bytes:
    """`new` with the changes from `old` to `head`, by id. The rows of `new`
    that do not change keep their bytes. Raise `TableConflict`."""
```

`rows` is a list of cells and not a dict, because a column name can appear
twice. `read_table`, `merge_rows`, `table_ids` and `duplicate_id_issues` get
`header_rows=1`.

### `pipeline.py` and `bundle.py`

```python
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from enacit4r_contrib.caps import Caps
from enacit4r_contrib.issues import Issue, Report
from enacit4r_contrib.repo import Source


@dataclass(frozen=True)
class Person:
    """Who sends the request. The project gives it."""

    id: str  # stable, random, public. A value with "@" or a space is refused
    name: str = ""
    email: str = ""  # an address that the project verified
    other_emails: Sequence[str] = ()  # verified too, only to find the owner
    contributor: bool = True
    curator: bool = False
    fields: Mapping[str, str] = field(default_factory=dict)


class Refused(Exception):
    """The sink can't take this bundle. The router answers 422."""

    issues: list[Issue]


class Pipeline:
    def __init__(
        self,
        validate: Validator,
        sink: Sink,
        *,
        max_open: int = 25,
        max_open_per_person: int = 5,
        caps: Caps | None = Caps(),
    ) -> None: ...

    async def submit(
        self,
        bundle: Bundle,
        contributor: Contributor,
        intake: Sequence[Issue] = (),
        *,
        person: Person | None = None,
    ) -> tuple[Report, Receipt | None]: ...


def source(bundle: Bundle, path: str) -> Source:
    """In `bundle.py`. The bytes of a dict bundle, the `Path` of a
    `FileBundle`, or the `Blob` of a kept file."""
```

`FileBundle` gets `keep(path, data, blob)`: it writes the git content on the
disk for the validator, and remembers the `Blob`. `BranchMoved` gets
`reason` and `head_sha`.

`Receipt` does not change (`id` and `url`). `Pipeline` knows nothing of a
pull request. `check` runs the caps too, and the edit is in the sink. This
keeps the place for [other sinks](#after-10-a-contribution-that-is-an-issue).

`Pipeline` gives `person` to a sink only when there is one. So `DraftSink`
and the sinks of the projects still work when there is no `identity`. With
an `identity`, a custom sink must accept `person`, and `DraftSink` ignores
it.

### `sinks.py`

```python
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from enacit4r_contrib.issues import Report
from enacit4r_contrib.lfs import LfsStore
from enacit4r_contrib.pipeline import Bundle, Contributor, Person, Receipt
from enacit4r_contrib.prepare import Base, Changes, Prepare, Taken, merge_tables
from enacit4r_contrib.repo import Repo


@dataclass(frozen=True)
class PullReceipt(Receipt):
    number: int
    head_sha: str  # give it back to the next edit


class PullRequestSink:
    def __init__(
        self,
        repo: Repo,
        *,
        base: str,
        prepare: Prepare = merge_tables,
        protected: Sequence[str] = (),
        branch_prefix: str = "contrib/",
        reviewers: Sequence[str] | Callable[[], Awaitable[Sequence[str]]] = (),
        title: str = "Data contribution",
        today: Callable[[], date] = date.today,
        lfs: LfsStore | None = None,
    ) -> None:
        """protected: patterns of paths that `submit`, `update` and `propose`
        refuse. A path with a part that starts with a dot is always refused."""

    async def submit(
        self,
        bundle: Bundle,
        contributor: Contributor,
        report: Report,
        *,
        person: Person | None = None,
    ) -> PullReceipt: ...

    async def update(
        self,
        number: int,
        head_sha: str,
        bundle: Bundle,
        person: Person,
        *,
        check: Callable[[Bundle], Awaitable[Report]],
        keep: Mapping[str, str] | None = None,
    ) -> tuple[Report, PullReceipt | None]:
        """The edit of section 5. It calls `check` when the kept files are in
        the bundle. No receipt when the report has errors. Raise
        `NotAContribution`, `NotAllowed`, `BranchMoved` or `Refused`."""

    async def propose(
        self,
        branch: str,
        make: Callable[[Base, Taken], Awaitable[Changes]],
        *,
        title: str,
        body: str = "",
    ) -> PullReceipt:
        """A pull request that is not a contribution, like a withdrawal. Raise
        `Refused` for a protected path, and ValueError when `branch` starts with
        `branch_prefix`."""

    async def open_count(self, person_id: str | None = None) -> int: ...
```

`sinks.py` imports `LfsStore` only for the types, as today.

### `contributions.py` and `curation.py`

```python
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from fastapi import APIRouter

from enacit4r_contrib.lfs import LfsStore
from enacit4r_contrib.pipeline import Person
from enacit4r_contrib.repo import Contribution, PullFile, Repo
from enacit4r_contrib.tables import AddedRows


class NotAContribution(Exception):
    """Closed, from a fork, or with a branch that the library did not make."""


class NotAllowed(Exception):
    """Not the owner and not a curator. The router answers 403."""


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
    repo: Repo, number: int, *, base: str, branch_prefix: str = "contrib/"
) -> ContributionDetail: ...


def is_owner(contribution: Contribution, person: Person) -> bool:
    """The `Submitter-id`, or the addresses when the contribution has no id."""


def curation_router(
    repo: Repo,
    *,
    base: str,
    identity: Callable[..., Awaitable[Person | None]],
    branch_prefix: str = "contrib/",
    list_seconds: float = 60,
    lfs: LfsStore | None = None,
) -> APIRouter:
    """In `curation.py`."""
```

`Contribution` gets `submitter_id: str = ""`. `open_contributions` keeps its
signature, and now leaves out a pull request from a fork.

| Route                                      | Who              | What it gives                                  |
| ------------------------------------------ | ---------------- | ---------------------------------------------- |
| `GET /contributions`                       | `curator`        | The open contributions, newest first, kept for 60 seconds. `?fresh=true` skips the cache |
| `GET /contributions/{number}`              | Owner, `curator` | The `ContributionDetail`, `head_sha` and `mine` |
| `GET /contributions/{number}/files/{path}` | Owner, `curator` | One file that the pull request adds, read from LFS if necessary. Any other path gives 404 |
| `POST /contributions/{number}/refresh`     | `curator`        | Calls `refresh_one` and waits for it. Gives a `Refreshed`: `outcome`, `head_sha` and `issues` |

A visitor gets 401, and a person without the right gets 403. The detail is
kept for 10 minutes, with the head sha as key, so a new commit makes a new
entry. Use `{number:int}` in the paths. Then `/contributions/jobs/{job}` of
`contribution_router` still works.

The refresh answers 200 for each `outcome`, also for a conflict, because the
page must show the issues. It has no body. It takes some seconds, so it needs
no job. A withdrawal is not a contribution, so the route gives 404 for it.
The curator uses the workflow for this one.

`LfsStore` gets one method, `download(pointer: bytes) -> AsyncIterator[bytes]`.

### `contribution_router`

No new argument. `identity` now gives a `Person`, and it adds one route:

- `POST /contributions`: the name, the address and `fields` of the `Person`
  replace the ones of the form. With `identity`, a visitor gets 401.
- `PUT /contributions/{number}`: the edit. The route exists only when there
  is an `identity` and the sink has an `update`, so not for `DraftSink`. The
  router gives `check`: the issues of the intake, then `Pipeline.check`.
- `PUT` takes `files`, `head_sha` and `keep`, and no field for the
  contributor. It answers 200 with the report and each field of the receipt
  (`id`, `url`, `number`, `head_sha`). With `background=True`, it answers
  202 and a job, as `POST` does. Then the answers of the table below are the
  `status` of the job.
- `POST /validate` stays open to each visitor.

| Answer of `PUT` | When                                                    |
| --------------- | ------------------------------------------------------- |
| 401             | No sign-in                                              |
| 403             | Not the owner and not a curator, or not a contributor   |
| 404             | `NotAContribution`                                      |
| 409             | `BranchMoved`, with `reason` and `head_sha`             |
| 422             | The report has errors, or `Refused`                     |
| 429             | The rate limit, the same as `POST`                      |
| 502             | The git host or the LFS server failed                   |

`POST /contributions` also answers 422 for `Refused`. In 0.9.0, a duplicate
id that only the sink saw was a 502.

### `refresh.py`, `ids.py`, `command.py` and `caps.py`

```python
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from enacit4r_contrib.issues import Issue
from enacit4r_contrib.pipeline import Bundle
from enacit4r_contrib.repo import Repo

PREFIXES = ("contrib/", "withdraw/")


@dataclass(frozen=True)
class Refreshed:
    number: int
    outcome: Literal["current", "refreshed", "conflict", "moved"]
    head_sha: str
    issues: Sequence[Issue] = ()


async def refresh_one(
    repo: Repo, number: int, *, base: str, prefixes: Sequence[str] = PREFIXES
) -> Refreshed:
    """In `refresh.py`. Raise `NotAContribution` when it is closed, from a fork,
    or with another prefix."""


async def refresh_all(
    repo: Repo, *, base: str, prefixes: Sequence[str] = PREFIXES
) -> list[Refreshed]:
    """In `refresh.py`. `refresh_one` for each open one, the oldest first."""


async def used_twice(repo: Repo, number: int, *, base: str) -> list[Issue]:
    """In `ids.py`. The ids of this pull request that the base branch or an
    older open contribution has."""


@dataclass(frozen=True)
class Caps:
    csv_bytes: int = 16 * 2**20
    csv_cells: int = 1_000_000
    photo_pixels: int = 50_000_000
    issues_per_file: int = 1000
    issues: int = 10_000


def check_caps(bundle: Bundle, caps: Caps) -> list[Issue]: ...


def cut_issues(issues: Sequence[Issue], caps: Caps) -> list[Issue]: ...
```

`caps.py` imports `Bundle` only for the types, because `pipeline.py` imports
`caps.py`.

The two actions, `refresh/` and `check-ids/`, are composite. They only run
`python -m enacit4r_contrib.refresh` and `python -m enacit4r_contrib.ids`
with `uv`, from the version of the library that the workflow names. The two
commands take the same `--host`, `--repo`, `--base` and `--number`, read by
`command.py`. `ids` always needs a number, and `refresh` takes all the
contributions without it. `ids` prints the numbers and exits with 1 when one
is used twice. They need no checkout of the data repository. `check-ids`
runs on `pull_request` with the default token, which only reads.

`--host` is a path to import, `module:Class`. So `refresh.py` and `ids.py`
don't name GitHub. Only `action.yml` does.

No command and no workflow has a list of tables. They read `.contrib.toml`
on the base branch.

### The extra `lfs`

`lfs.py` needs only `httpx2`, but today this package is in the extra
`github`. It gets its own extra:

```toml
[project.optional-dependencies]
lfs = ["httpx2>=2.16,<3"]
```

- The extra `github` keeps `httpx2`. So a project on GitHub changes nothing.
- A project on another host installs `enacit4r-contrib[lfs]`. It gets
  `LfsStore` with no GitHub package. One day, it also takes the extra of its
  own host class.
- A project with no photos in LFS does not need it.

### Wire the accounts, after the Keycloak test

The routers do not change. `Roles.person` gives the `Person`:

```python
from enacit4r_contrib.academic import is_academic
from enacit4r_contrib.admin import account_router, admin_router
from enacit4r_contrib.keycloak import KeycloakAccounts
from enacit4r_contrib.roles import Roles

accounts = KeycloakAccounts(
    "https://enac-it-sso2.epfl.ch",
    "external",
    "my-app-api",
    client_secret,
    clients=["my-app-ui"],
)
roles = Roles(accounts.account, accounts, permissions=repo, is_academic=is_academic)

app.include_router(account_router(roles, accounts))
app.include_router(admin_router(roles, accounts), prefix="/admin")
app.include_router(contribution_router(pipeline, allow=allow, identity=roles.person))
app.include_router(curation_router(repo, base="main", identity=roles.person))
```

### `account.py`, the shared types

After the Keycloak test. This is the full source of the file. The branches
use it as it is.

```python
"""The types that the sign-in, the roles and the routers share.

This module imports nothing from the library and needs no extra."""

from dataclasses import dataclass
from typing import Literal, Protocol

Role = Literal["viewer", "contributor", "curator", "admin"]
AppRole = Literal["contributor", "curator", "admin"]
GrantSource = Literal["app", "host", "academic"]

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

    source: GrantSource
    role: Role
    detail: str = ""


@dataclass(frozen=True)
class Access:
    """The role of an account, and where it comes from."""

    account: Account
    role: Role | None  # None: the account is blocked
    grants: tuple[Grant, ...] = ()  # also filled for a blocked account
    host_login: str | None = None
    host_permission: str | None = None  # the word of the git host: "write"
    stale: bool = False  # the git host or Keycloak did not answer: an old value

    def at_least(self, minimum: Role) -> bool:
        if self.role is None:
            return False
        return ROLE_ORDER.index(self.role) >= ROLE_ORDER.index(minimum)


@dataclass(frozen=True)
class HostUser:
    """An account of the git host, and what it can do on the data repository."""

    id: str  # the number on the host, as text
    login: str
    permission: str  # the word of the host, for the page: "write", "Developer"
    role: Role | None  # what this gives here: "admin", "curator" or None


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

    host: str  # the alias of the git host in Keycloak, as in `Identity.provider`

    async def user(self, user_id: str) -> HostUser | None:
        """None when the number does not exist. `role` is None when the person
        has no right to write."""
        ...

    async def collaborators(self) -> list[HostUser]: ...
```

### `testing_accounts.py`, the fakes

This is the full source too. The tests of the branches use it.

```python
"""In-memory `Directory` and `Permissions`, for your own tests."""

from dataclasses import dataclass, field, replace

from enacit4r_contrib.account import (
    ROLE_ORDER,
    Account,
    AppRole,
    HostUser,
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
    users: dict[str, HostUser] = field(default_factory=dict)  # number -> user
    host: str = "github"
    fail_on: str | None = None

    def _maybe_fail(self, method: str) -> None:
        if self.fail_on == method:
            raise RuntimeError(f"{method} failed (fail_on)")

    async def user(self, user_id: str) -> HostUser | None:
        self._maybe_fail("user")
        return self.users.get(user_id)

    async def collaborators(self) -> list[HostUser]:
        self._maybe_fail("collaborators")
        return list(self.users.values())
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
    ) -> None:
        """client_id: the backend client, which holds the five roles.
        clients: the frontend clients. A token with another `azp` is refused.
        invite_redirect: where the link of the mail sends the person after."""
```

It also has each method of `Directory`. Points for the builder:

- Each call to Keycloak goes through `KeycloakService` and
  `KeycloakAdminService` of `enacit4r-auth` 0.9.0 (see section 2). Don't
  import `keycloak` here. If a call is missing, add it in `enacit4r-auth`.
- `set_role` removes the two other app roles. `invite` reads the current role
  first, and never lowers it. These two rules are here, not in
  `enacit4r-auth`.
- The five client roles must exist. If one is missing, raise an error with
  its name at the first call.

For the builder of `enacit4r-auth`, the async calls of python-keycloak are
`a_get_client_role_members`, `a_get_user_social_logins`,
`a_assign_client_role`, `a_delete_client_roles_of_user`, `a_create_user` and
`a_send_update_account`. `decode_token` takes the public key in `key`. Read
all the pages of the members: without `max`, Keycloak can cut the list.

### `roles.py` and `academic.py`

```python
import time
from collections.abc import Awaitable, Callable, Sequence

from enacit4r_contrib.account import (
    Access,
    Account,
    Directory,
    HostUser,
    Permissions,
    Role,
)
from enacit4r_contrib.pipeline import Person


def resolve(
    account: Account,
    *,
    host_user: HostUser | None = None,
    academic: bool = False,
) -> Access:
    """The rule of section 3, with no call and no cache."""


class Roles:
    current: Callable[..., Awaitable[Access | None]]
    """A FastAPI dependency: the access of the person, None with no sign-in."""

    person: Callable[..., Awaitable[Person | None]]
    """The `identity` of the routers. `id` is the Keycloak id, `email` is the
    verified address, and `curator` means curator or more. `contributor` needs
    the role and a verified address. A blocked account gets 403 `blocked`."""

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
        """permissions=None: no `host` source. is_academic=None: no academic one."""

    def require(self, minimum: Role) -> Callable[..., Awaitable[Access]]:
        """A dependency: 401 `sign_in`, 403 `blocked`, or 403 `needs_<minimum>`."""

    def reviewer(self, minimum: Role = "curator") -> Callable[..., Awaitable[str]]:
        """The `reviewer` dependency of `review_router`: it returns the name and
        the address of the person."""

    async def access(self, account: Account, *, fresh: bool = False) -> Access:
        """fresh=True reads the account, its links and the git host again."""

    async def access_all(self, accounts: Sequence[Account]) -> list[Access]:
        """For the admin page. It calls `collaborators()` once, and `user()`
        only for a linked number that is not in the list."""

    def forget(self, account_id: str) -> None:
        """Drop what the cache holds on this account."""


def is_academic(email: str, extra_domains: Sequence[str] = ()) -> bool:
    """In `academic.py`. The rules of `auth/roles.py` of resslab-hub: the swot
    list, its stoplist, and the extra domains first."""
```

`Roles` reads the link whose provider is `permissions.host`, and gives its
number to `permissions.user`.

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
| `GET /account`                    | Signed in | The access of the person. `?fresh=true` skips the cache. A blocked person gets 200 and `role: null` |
| `POST /account`                   | Signed in | The join. Gives the same answer. A blocked person does not join |
| `GET /admin/accounts`             | `admin`   | The access of each member                             |
| `PATCH /admin/accounts/{id}`      | `admin`   | `{"app_role": "curator"}`, `{"app_role": null}`, `{"blocked": true}`. Gives the new access |
| `POST /admin/invitations`         | `admin`   | `{"email": ..., "role": ...}`. Gives `{"mailed": true}` |

`PATCH` answers 403 `cannot_change_self` on the row of the admin, and 404
for an account that is not a member. `PATCH` and `POST /admin/invitations`
call `roles.access(admin, fresh=True)` first. If the result is `stale`, they
answer 503. An access in JSON:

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
    { "source": "host", "role": "admin", "detail": "admin" }
  ],
  "host_login": "ada",
  "host_permission": "admin",
  "stale": false
}
```

`Permissions` moves from `repo.py` to `account.py`, with the two new methods.
`repo.py` imports it from there, so the old import still works. `GitHubRepo`
and `FakeRepo` get `host`, `user` and `collaborators`. `FakeRepo` gets one
more field: `users: dict[str, HostUser]`.

`identity.py` (`github_reviewer`) is the only other module that names GitHub.
It goes away with the roles.

### Breaking changes from 0.9.0 to 0.10.0

| Change                                                        | What to do                                                  |
| ------------------------------------------------------------- | ----------------------------------------------------------- |
| The actions `ingest/` and `withdraw/` are gone                | Remove the ingest workflow, and open a pull request in the withdraw one. Add "Refresh", and `check-ids` for a counter |
| `GitHubPRSink` is now `PullRequestSink`                       | Change the name. It works for each git host                 |
| `GitHubPRSink(folder=...)` and the `submissions/` mode are gone | Write `.contrib.toml`, and a `prepare` if necessary        |
| `GitHubPRSink(table=t)`                                       | Write the table in `.contrib.toml`, in the data repository  |
| `Plan` takes paths of the repository and writes nothing       | `return await plan.changes(base)`                           |
| `Plan.apply`, `check` and `remove`, `read_folder` and `run` are gone | `FolderBase` for the tests. Write your own command line |
| `csv_lines` takes bytes                                       | Give the content, not the path                              |
| `identity` gives a `Person`, not a dict                       | Build a `Person`. The other values go in `fields`           |
| With `identity`, a visitor can't send a contribution          | Leave `identity` out to let visitors send                   |
| With `identity`, a custom sink gets `person`                  | Add `person=None` to its `submit`                           |
| The sink refuses a file that exists on the base branch        | Give a new name to the file                                 |
| The sink refuses a path with a part that starts with a dot    | Nothing for data. Add `protected` for the folders with code |
| A custom `Repo` class                                         | Add the new methods of `repo.py`, and `PullInfo.fork`       |
| `TableError` and `DuplicateIds` from `GitHubPRSink.submit`    | Catch `Refused`. `merge_rows` still raises them             |
| `merge_rows` keeps the bytes of the old rows                  | Nothing. The BOM and the quotes stay                        |
| The caps are on, and the limit of 5 per account               | `Pipeline(caps=None)` turns the caps off. `max_open_per_person` changes the limit |
| `open_contributions` leaves out the forks                     | Nothing                                                     |

An open pull request with a `submissions/` folder must be merged or closed
before the upgrade. The old actions still work with their old tag. Merge
`.contrib.toml` in the data repository before the new backend starts.

### Breaking changes from 0.10.0 to 1.0.0

| Change                                                         | What to do                            |
| -------------------------------------------------------------- | ------------------------------------- |
| `identity.github_reviewer` and `keycloak_github_login` are gone | `Roles.reviewer()`                   |
| A custom `Permissions` class                                   | Add `host`, `user` and `collaborators` |
| The `Submitter-id` is the Keycloak id, if you use the accounts | Merge or close the open contributions before |

A project that keeps its own sign-in changes nothing else. It still gives
its own `identity`.

### The extra `keycloak`

```toml
[project.optional-dependencies]
keycloak = [
    "enacit4r-auth @ git+https://github.com/EPFL-ENAC/enacit4r-auth@0.9.0",
    "pyswot>=0.6,<1",
]

[tool.hatch.metadata]
allow-direct-references = true
```

`enacit4r-auth` is not on PyPI, so the dependency is a git link. 0.9.0 does
not exist yet (see section 2). With 0.8.0, it resolves together with the
`github` extra on Python 3.12 (tested on 2026-12-15). A project that also has
`enacit4r-auth` must use the same tag.

## After 1.0: a contribution that is an issue

Nothing to build now. This section only makes sure that it stays possible.

In Datalakes, experts look at the data online and report a problem. The
report is an issue in the data repository. Later, a pull request fixes the
data. This idea comes from Yannick Marcon.

How it plugs in:

- A new sink, for example `TicketSink`. `submit` opens an issue with the text
  of the report, and gives a `Receipt` (`id` and `url`). `open_count` counts
  the open issues with the label of the library. It has no `update`, no
  `prepare` and no tables.
- A small protocol next to `Repo`, with two methods: open a ticket, and list
  the open ones with a label. The word is "ticket", because an `Issue` in
  this library is already a problem in a file. `GitHubRepo` can have the two
  protocols, so the project still gives one object.
- The fix is `PullRequestSink.propose`, with `Fixes #12` in the body. GitHub
  and GitLab close the issue when the pull request is merged in the default
  branch.
- An issue has no commit. So the `Submitted-by` and `Submitter-id` lines go
  at the end of its text, in the same format.

Does something in this note block it?

| Part | Stays general? |
| ---- | -------------- |
| `Sink` | Yes: `submit` and `open_count`. The edit is only in `PullRequestSink` |
| `Receipt` | Yes: `id` and `url`. The number and the `head_sha` are in `PullReceipt` |
| `Pipeline` | Yes: the caps, the validator, the two limits of open contributions. It never names a pull request |
| `Person`, `Contributor` | Yes. A project can give its own model for the form (the dataset, the column, the period) |
| `contribution_router` | Yes. `PUT` exists only when the sink has an `update` |
| `prepare`, `Plan`, the refresh, the ids, `curation_router` | No, and this is on purpose. They belong to the pull request sink |

One thing must change on that day: `read_upload` refuses an upload with no
file ("No files to submit"), and a report can have none. A project that wants
the two uses two routers, each one with its own `Pipeline`.

## Work split

Code is in `enacit4r_contrib/`, tests in `tests/`, docs in `docs/`.

### 0.10.0: three steps

One pull request is too big to review. So there are three branches, one after
the other. Each one starts from `main` when the one before is merged, and has
its own pull request. Nobody makes a tag before the end, so the projects on
0.9.0 see nothing.

| Step | Branch | What is in it | It starts when |
| ---- | ------ | ------------- | -------------- |
| (a)  | `feat/pr-first` | The protocol, `.contrib.toml`, `prepare`, `Plan`, the protected paths, `submit`, `propose`, `Person` | Now |
| (b)  | `feat/pr-edit` | The edit, the read back, the routes of the review page, the kept files, LFS | (a) is on `main` |
| (c)  | `feat/pr-refresh` | The refresh at two speeds, its action, its route | (b) is on `main`, and the tests 1 and 2 [before step (c)](#what-is-tested-and-what-to-test-before-step-c) pass |
| guilbep | `feat/caps-and-ids` | The caps, the numbers used twice, the tests with the data of eesd | (a) is on `main`. It does not wait for (b) and (c) |
| Release | `chore/release-0.10.0` | The version | The four are on `main` |

After each step, `main` works:

- After (a), it does what 0.9.0 does, with the real files. The other
  contributions on the same table are in conflict after a merge, the same as
  in 0.9.0 with `table=`.
- After (b), people can also edit and read back.
- After (c), the conflicts go away.

The files of each step. Two steps can change the same file, because they are
never open together. The files of guilbep are in no other list after (a).

| Step | Code | Tests | Docs |
| ---- | ---- | ----- | ---- |
| (a)  | `prepare.py`, `command.py`, `caps.py` (empty functions), `ingest.py`, `tables.py` (all but `merge_table`), `sinks.py` (`submit`, `propose`), `repo.py`, `github.py` and `testing.py` (the reads, `create_branch_commit`, `fork`), `pipeline.py`, `bundle.py` (`source`), `contributions.py` (the forks, `submitter_id`), `trailers.py`, `api.py` (`Person`, `Refused`), `drafts.py` (only `person`), `__init__.py`. Removes `ingest/` and `withdraw/` | `test_prepare.py`, `test_command.py`, `test_ingest_lib.py`, `test_tables.py`, `test_sinks.py`, `test_github.py`, `test_testing.py`, `test_pipeline.py`, `test_bundle.py`, `test_contributions.py`, `test_trailers.py`, `test_api.py`, `test_background.py`, `test_drafts.py`, `test_memory.py`. Removes `test_ingest_action.py`, `test_withdraw_action.py` | `prepare.md` (new), `sinks.md`, `tables.md`, `testing.md`, `http-api.md`, `sign-in.md` (only `identity`), `validators.md`, `github-app.md`, `index.md`, `getting-started.md`, `curation.md`, `drafts.md` and `adopt.md` (only the dead links and the old names), `README.md`, `CLAUDE.md`, `zensical.toml`. Removes `ingest.md`, `withdraw.md` |
| (b)  | `sinks.py` (`update`), `contributions.py` (`get_contribution`, `read_contribution`, `is_owner`), `curation.py` (the `GET` routes), `api.py` (`PUT`), `bundle.py` (`keep`), `repo.py`, `github.py` and `testing.py` (`commit_on_branch`), `lfs.py` (`download`), `__init__.py`, `pyproject.toml` and `uv.lock` (the extra `lfs`) | `test_curation.py`, `test_sinks.py`, `test_contributions.py`, `test_api.py`, `test_background.py`, `test_bundle.py`, `test_github.py`, `test_testing.py`, `test_lfs.py`, `test_memory.py` | `curation.md`, `http-api.md`, `sinks.md` |
| (c)  | `refresh.py`, the action `refresh/`, `tables.py` (`merge_table`), `repo.py`, `github.py` and `testing.py` (`merge_commit`, `comment`), `curation.py` (the route of the refresh), `sinks.py` and `trailers.py` (`Refreshed-from`, the `reason` of the 409), `__init__.py` | `test_refresh.py`, `test_tables.py`, `test_github.py`, `test_testing.py`, `test_curation.py`, `test_sinks.py`, `test_trailers.py`, `test_api.py` | `refresh.md` (new), `curation.md`, `http-api.md`, `github-app.md`, `CLAUDE.md`, `zensical.toml` |
| guilbep | The body of `caps.py`, `ids.py`, the action `check-ids/` | `test_caps.py`, `test_ids.py`, `test_eesd.py` | `counters.md` (new, with its line in the nav), `contribution-pipelines.md` |
| Release | The version in `pyproject.toml` and `uv.lock` | None | `CHANGELOG.md`, the version in the examples of the docs |

In step (a), `caps.py` does nothing yet: `check_caps` gives an empty list,
and `cut_issues` gives the same list back. `Pipeline` already calls the two.
So guilbep fills them and changes no other file.

A step is done when `make lint`, `make test` and `make docs-build` pass, its
docs pages are up to date, and it has tests for all of this:

Step (a):

- One contribution that adds rows to several tables, in one pull request.
- A `prepare` that gives counter ids. Two uploads at the same time get two
  numbers.
- A table with four header rows keeps its BOM and the bytes of the old rows.
- `.contrib.toml`: no file, an unknown key, and a table that does not exist
  all give an error.
- `submit` and `propose` refuse `.github/workflows/x.yml`,
  `data/.gitattributes`, `.gitmodules` and a path of `protected`, also when
  `prepare` gives them. Nothing is written.
- `Plan` and a withdrawal with `propose`, with no checkout.
- The memory does not grow with the upload.

Step (b):

- An edit by the owner, and by a curator with `Edited-by`. Another person
  gets 403.
- A branch that moved gives 409, a closed pull request or a fork 404.
- A kept photo is not sent again, and gets its new name.
- `update` refuses the protected paths too.
- The read gives the new rows, the changed rows as a warning, and the photo
  in place of its LFS pointer.
- The owner is found by the id, and by the address for an old contribution.
- `lfs.py` can be imported with the extra `lfs` alone.

Step (c):

- Two open contributions on one table. After the merge of the first one, the
  refresh of the second one gives a branch with no conflict.
- `refresh_one` and `refresh_all` write nothing when there is nothing to do.
- A conflict writes one comment, and not a second one.
- A pass that stops after one contribution, then a new pass: the result is
  the same as with one full pass.
- The branch moves during the refresh: it starts again from the new head.
- A save after a refresh gets 409 with `refreshed`.
- The route: 200 for a curator, 403 for the owner, 404 for a withdrawal.
- The action runs on the test repository, by hand with a number and after a
  merge.

The points of guilbep:

1. The caps of the Rust backend: `check_caps` and `cut_issues`.
2. The numbers used twice: `used_twice` and the action `check-ids/`.
3. `test_eesd.py`: a small copy of the two CSVs of eesd, with four header
   rows and the names that appear twice. `submit` and a withdrawal first,
   then `update` when (b) is on `main`, and a refresh when (c) is. If a
   signature does not fit, say it on the pull request of the open step, and
   don't change the file.
4. In the repositories of eesd: `.contrib.toml`, `prepare` and `withdraw` in
   `mmw-data`, the validator that accepts a kept pointer, the workflows, and
   the backend back to Python.

He also runs the tests before step (c), on his test repository. He can start
them now, because they need no code of the library.

The review also offers `prepare`, the open ids, `header_rows` and `Plan`.
They stay in step (a), because the two next steps need them.

Two docs pages are out of date. Step (a) fixes `validators.md` (the link to
`contribution.py` is dead). guilbep fixes `contribution-pipelines.md` (the
xlsx of eesd is gone).

### After the Keycloak test: `feat/keycloak-accounts` and `feat/roles`

The two branches wait. They start from `main` with 0.10.0.

The shared types are in `account.py`. The first commit of
`feat/keycloak-accounts` has only `account.py` and `testing_accounts.py`,
copied from this note. `feat/roles` takes this commit with `git cherry-pick`
before it starts. No branch changes these two files after. If a type is
wrong, the branch stops and says it.

| Branch                   | Code                                                                                   | Tests                                                       | Docs                                                             |
| ------------------------ | -------------------------------------------------------------------------------------- | ----------------------------------------------------------- | ---------------------------------------------------------------- |
| `feat/keycloak-accounts` | `account.py`, `testing_accounts.py`, `keycloak.py`, `pyproject.toml` (the extra), `uv.lock` | `test_account.py`, `test_testing_accounts.py`, `test_keycloak.py` | `sign-in.md`                                         |
| `feat/roles`             | `roles.py`, `academic.py`, `admin.py`, removes `identity.py`. `host`, `user` and `collaborators` in `repo.py`, `github.py` and `testing.py` | `test_roles.py`, `test_academic.py`, `test_admin.py`, `test_github.py`, `test_testing.py`, removes `test_identity.py` | `roles.md` (new) |
| Wiring, after the merge of the two | `__init__.py`, the version                                                   | `test_wiring.py`: the full example with the fakes           | `CHANGELOG.md`, `README.md`, `CLAUDE.md`, `zensical.toml`, `index.md`, `getting-started.md`, `drafts.md`, `adopt.md`, `migrate-1.0.md` (new) |

- `feat/keycloak-accounts` never computes a role.
- `feat/roles` uses the two fakes, and needs no Keycloak and no GitHub. It
  adds no dependency: `pyswot` comes from the first branch. Until the merge,
  it runs its tests with `uv run --with "pyswot>=0.6,<1" pytest`, and skips
  `test_academic.py` when the package is missing (`pytest.importorskip`).
- Before the two branches, `enacit4r-auth` 0.9.0 must be out: the three fixes
  and the functions of section 2. This is a pull request in the repository
  of `enacit4r-auth`, and Yannick reviews it. `feat/roles` does not need it.

## Open questions

Each question has the choice of this note, and the answer of the review.
The builders use the choice of this note until there is an answer.

For Pierre:

| Question | This note | The review |
| -------- | --------- | ---------- |
| 1. Is it fine to drop `ADMIN_EMAILS`? | Yes | Yes |
| 2. Can an app admin block an admin of the data repository? | Yes, because the block wins over each source | Yes. The block only acts in the app, and another admin removes it |
| 3. Does resslab-hub keep its own table for the access requests? | Yes | Yes |
| 4. [resslab-hub-gap.md](resslab-hub-gap.md) says "EPFL owns both". Can the lab or the TTO write a yes? The link goes on that page (no link yet) | Ask for it before someone copies code of resslab-hub | Get it, because this is a legal statement |

For OPS:

| Question | The review |
| -------- | ---------- |
| 1. Which version of Keycloak runs on `enac-it-sso2.epfl.ch`? | Test it first |
| 2. Are "Verify email" on, "Trust email" off and the sync mode not `force`? AREMA shares the `realm`, so a change touches its users too | Test it first. OPS can say no, because AREMA and platyp use the `realm` |
| 3. Can you add ORCID, and which ORCID record owns the client? A lab or a team record is better than a personal one | Test it first |
| 4. Can fine-grained admin permissions limit the service account of a project to its own client roles? | Keep the question. One stolen secret can change each account |
| 5. How long does an access token live on `external`? | Write the longest delay of a block in the docs |
| 6. Can each user link an account, and see the "Linked accounts" page? | Test it first |
| 7. Is an extension for the e-mail code possible later? | No answer |
| 8. Can EPFL people sign in to `external` with their EPFL account (Entra ID)? | No answer |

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
  [collaborators](https://docs.github.com/en/rest/collaborators/collaborators),
  [git trees](https://docs.github.com/en/rest/git/trees),
  [rate limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api),
  [start a workflow from a workflow](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow),
  [events of a pull request](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request),
  [concurrency](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency),
  [cancel of a run](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-cancellation),
  [wait timer](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments#wait-timer),
  [price of a minute](https://docs.github.com/en/billing/concepts/product-billing/github-actions),
  [permissions of an App](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/choosing-permissions-for-a-github-app),
  [`linguist-generated`](https://docs.github.com/en/repositories/working-with-files/managing-files/customizing-how-changed-files-appear-on-github),
  [rules of a branch](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets),
  [create-github-app-token](https://github.com/actions/create-github-app-token).
- GitLab: [commits](https://docs.gitlab.com/api/commits/),
  [repositories](https://docs.gitlab.com/api/repositories/),
  [merge requests](https://docs.gitlab.com/api/merge_requests/),
  [members](https://docs.gitlab.com/api/project_members/),
  [roles](https://docs.gitlab.com/user/permissions/),
  [project access tokens](https://docs.gitlab.com/user/project/settings/project_access_tokens/),
  [CI job token](https://docs.gitlab.com/ci/jobs/ci_job_token/),
  [delayed jobs](https://docs.gitlab.com/ci/jobs/job_control/),
  [quick actions](https://docs.gitlab.com/user/project/quick_actions/),
  [OIDC provider](https://docs.gitlab.com/integration/openid_connect_provider/),
  and the source of the
  [LFS pointers](https://gitlab.com/gitlab-org/gitlab/-/blob/master/app/services/lfs/file_transformer.rb)
  and of the [LFS check](https://gitlab.com/gitlab-org/gitlab/-/blob/master/lib/gitlab/checks/lfs_integrity.rb).
  Keycloak: [GitLab provider](https://github.com/keycloak/keycloak/blob/26.8.2/services/src/main/java/org/keycloak/social/gitlab/GitLabIdentityProvider.java).
- Git LFS: [batch API](https://github.com/git-lfs/git-lfs/blob/main/docs/api/batch.md).
- eesd: [the data repository](https://github.com/EPFL-ENAC/eesd-modern-masonry-walls-data)
  with `mmw-data`, and [the site](https://github.com/EPFL-ENAC/eesd-modern-masonry-walls-db)
  with the Rust backend and its caps.
- This project: [issue #13](https://github.com/EPFL-ENAC/enacit4r-contrib/issues/13)
  and the [review of guilbep](https://github.com/EPFL-ENAC/enacit4r-contrib/pull/15).
- EPFL: [enacit4r-auth 0.8.0](https://github.com/EPFL-ENAC/enacit4r-auth/tree/0.8.0),
  the docs and the code of resslab-hub and AREMA, and the wiki page
  "Keycloak SSO - EPFL login". The wiki names only the realms `EPFL` and
  `EPFL_inside`, so it needs an update for `external`.
