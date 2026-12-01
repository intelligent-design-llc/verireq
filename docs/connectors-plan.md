# Connector plan

This is a plan. None of these connectors ship in the current build. Today the only interchange with these tools is a ReqIF file you import or export yourself.

IBM DOORS, DOORS Next, Dassault Cameo, MagicDraw, Eclipse Capella, and SysML are names that belong to their owners. VeriReq is not affiliated with them and does not claim a certified connection.

Every connector stays off until someone sets its URL and credentials. Requirement text must not be sent to a server that is not allowed to receive it. A live test belongs behind a pytest marker, the same way the Jira live test does, and it cleans up what it creates.

## Recommended order

1. SysML v2 API, against the pilot server on a machine you control.
2. Eclipse Capella, through the Requirements Viewpoint and the ReqIF file we already write.
3. DOORS Next, through OSLC Requirements Management.
4. Cameo and MagicDraw. Reuse the SysML v2 client where the tool exposes it, and add a SysML v1 path only for models that do not.
5. Classic DOORS, through DXL or a ReqIF round trip. Do this last.

The first two can be tested without a paid license. The last three need a licensed server or client before a live test means anything.

## SysML v2 API

**Approach.** A small HTTP client for the REST API in the SysML v2 pilot, the same shape as the Jira connector: a base URL from the environment, timeouts, HTTPS for anything that is not localhost, no token in logs or in the page. Read elements, create or update a requirement, and store the remote id on the requirement so a second push updates instead of duplicating. Contract tests use recorded responses from the pilot. A `sysml_v2_live` marker runs only when the base URL is set.

**Auth.** The local pilot is the instance to use. Read its current README for the auth it actually expects, and put that in environment variables, not in the repo. Do not point a live test at a shared public server unless that server is allowed to store the requirement text.

**Test instance.** The pilot implementation is the open repository [Systems-Modeling/SysML-v2-API-Services](https://github.com/Systems-Modeling/SysML-v2-API-Services). It runs locally with PostgreSQL. The SysML v2 Submission Team also hosts a server; that one is a convenience, not the default for controlled text. No Dassault or IBM license is required.

**Effort.** One client module, recorded fixtures, and an opt-in live test. About the size of the Jira connector. No UI beyond a base URL and a "Test connection" button if we copy that pattern.

**Risks.** The pilot and the specification can move apart. Element ids and paging need to be taken from the version we record, not assumed. A model that only speaks SysML v1 will not answer this API.

## Eclipse Capella

**Approach.** Capella is open source (Eclipse Public License). The Requirements Viewpoint add-on imports a ReqIF file and links architecture elements to those requirements. The first slice is not a new network client. It is a ReqIF file Capella's importer accepts, checked against a file Capella has written back, including the diff/merge import the viewpoint already does. A later slice can read the local model only if we decide a desktop plugin is worth it. There is experimental OSLC work around Capella; treat that as a separate project, not as this slice.

**Auth.** A local Capella project has no server login. Do not add an account. If a later slice talks to a shared Capella server product, that product's own login stays in the environment and off by default.

**Test instance.** Install Capella and the Requirements Viewpoint from [mbse-capella.org](https://mbse-capella.org/addons.html). No license fee. Record one import and one export on a fictional model and commit those files as fixtures. CI does not need a running Capella.

**Effort.** Narrow if we stop at fixtures and a mapping note. Much wider if we drive the Eclipse model from this process. Stop at the file unless a real Capella project is blocked on something ReqIF cannot carry.

**Risks.** Capella's importer is picky about attribute names and about a `.properties` sidecar in some exchanges. A file that round-trips through our own writer can still fail in Capella. The recorded fixture is the check that matters. The viewpoint is an add-on, not a guarantee that every Capella install has it.

## DOORS Next (OSLC RM)

**Approach.** Talk to DOORS Next as an OSLC Requirements Management client. Start at the project's root services document (`/rm/rootservices` on a Jazz server), find the service provider, the query capability, and the creation factory, then create or update a requirement and follow links. Keep the ReqIF file as the fallback for servers we cannot reach. Contract tests use recorded root-services, query, and create responses. A `doors_next_live` marker runs only when the server URL and credentials are set.

**Auth.** Jazz / Engineering Lifecycle Management uses OAuth 1.0 for friend/consumer access on many current servers: an administrator approves the consumer, and the user then grants a token. Some deployments also offer a form login or a personal token. Support the mechanism the test server actually has, and document it. Do not store a password in the repo. Send the token only to the configured host, and do not follow redirects off that host.

**Test instance.** A DOORS Next or ELM server. That is a licensed IBM product. A trial or an internal lab server is the realistic option. There is no free public DOORS Next that we should send requirement text to. The test project needs a component, a stream or baseline the test is allowed to write, and an artifact type that can hold a requirement.

**Effort.** Larger than the Jira connector. Service discovery, OAuth, query paging, and resource shapes are each their own piece. Expect a connector module, a recorded catalog fixture, and a live test that creates one artifact and deletes it.

**Risks.** OAuth 1.0 is easy to get wrong and easy to leak in logs. Configuration-aware projects (streams, baselines, changesets) mean a write can land in the wrong stream. Resource shapes differ by project template. A 403 can mean "no license" as well as "wrong role." None of that should be papered over with a silent retry.

## Cameo and MagicDraw

**Approach.** Two paths, in this order. If the model is exposed through the SysML v2 API, use the client from the first item and only add the Cameo-specific base URL and auth. If the model is still SysML v1, read and write through the tool's own API or through Teamwork Cloud, and map a requirement to the v1 element the project already uses. Do not pretend a v1 model speaks v2.

**Auth.** A Cameo or MagicDraw seat needs a Dassault license. Teamwork Cloud, when that is the server, adds its own user and token. Both stay in the environment. The connector stays off when they are unset.

**Test instance.** A licensed Cameo or MagicDraw install, plus a small fictional model. There is no free substitute that is actually Cameo. The SysML v2 pilot covers the API shape, not Cameo's license check or its v1 model. A live test waits until a license is available. Until then, contract tests can use a v2 recording from the pilot and a v1 recording taken once from a licensed seat.

**Effort.** Small once the SysML v2 client exists and the model speaks v2. A separate, similar-sized client if we also have to speak SysML v1 and Teamwork Cloud.

**Risks.** The license server can refuse a headless run. v1 and v2 models in the same project are easy to mix up. Teamwork Cloud versions do not all expose the same REST surface. A connector that only works on one build should say so.

## Classic DOORS

**Approach.** Classic DOORS does not speak OSLC the way DOORS Next does. Keep the ReqIF file as the path that works without the client. A direct connector is a DXL script, or a small program that drives the DOORS client, which reads modules and attributes and writes them back. The script should be data: attribute names and link modules come from configuration, not from a hard-coded schema. A second push updates the object whose requirement id is already stored, instead of creating another one.

**Auth.** The DOORS database user. A password or an existing client session. Never commit either. The live test runs on a machine that already has the client.

**Test instance.** A classic DOORS client on Windows and a database someone can write to. That is a licensed IBM product. There is no free classic DOORS. CI cannot host it. The automated check is a fixture of the DXL output or the ReqIF the client exports. The live test is opt-in and is expected to be skipped on GitHub.

**Effort.** The widest of the five, and the least useful in CI. Do it only after DOORS Next is real and a team still has classic modules that ReqIF cannot carry cleanly. Until then, the ReqIF file is the honest path.

**Risks.** DXL runs inside the client and can lock a module. Versions of DOORS disagree about attribute types. A script that works on one database can fail on another because the attribute names differ. Headless DXL is brittle. Treat a failed live test as "this seat is not set up," not as a reason to weaken the fixture tests.

## What not to do

- Do not mark any of these as shipped in the README, the roadmap, or the product UI.
- Do not send requirement text to a trial server, a Submission Team server, or a vendor cloud unless that destination is an explicit setting.
- Do not copy standard text or a vendor schema into the repo. Record response shapes we receive from a server we are allowed to call, and keep them free of real project data.
- Do not add a connector that calls out when its settings are blank. The default remains the local ReqIF file.
