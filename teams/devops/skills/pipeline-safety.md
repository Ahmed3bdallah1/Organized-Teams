How this team builds delivery that is safe to trust. A pipeline is code that holds the keys to production, so it gets the same care as the code it ships.

## Pipeline design

- Find the project's existing CI before writing anything (`.github/workflows`, `.gitlab-ci.yml`, `Jenkinsfile`, `azure-pipelines.yml`, `.circleci`, `bitrise.yml`, `codemagic.yaml`) and extend it. With none, use the platform that hosts the repository.
- Stage order, cheapest first: install from the lockfile, format and lint, static analysis, unit tests, build, integration tests, dependency audit, secret scan, security scan, publish the artifact, deploy to development, verify, test, staging, verify, then the production job behind its approval.
- Build once and promote that same artifact through the environments. Never rebuild per environment: what was tested must be what ships.
- Version every artifact with the release version plus the commit SHA, record its checksum, and link it to the pipeline run, so any running version traces to a commit. Generate an SBOM or provenance where the platform supports it.
- Pin everything: third-party actions and images by commit SHA or digest, tool versions, dependencies by lockfile (`npm ci`, `pip install --require-hashes`, `flutter pub get --enforce-lockfile`). Key caches on the lockfile hash and never cache credentials.
- Gates fail closed. No `continue-on-error`, `|| true` or `allow_failure` on a gate, no skipped required job. Branch protection requires the gates as status checks. Production deploys run only from the protected release branch or tag.
- Path filters may skip work unrelated to a change, never a gate on code that changed. A skipped gate counts as a failure of the gate unless the pipeline proves it was irrelevant.
- Pull requests from forks or untrusted sources run without secrets. Beware triggers that run untrusted code with secrets (such as `pull_request_target`).

## Secrets and credentials

- Secrets live only in the platform's secret store, scoped to the environment that needs them and to the jobs that use them. Production secrets are unreadable from development and staging jobs.
- Prefer short-lived federated credentials (OIDC to the cloud provider) over stored keys. Where a stored key is unavoidable, give it the narrowest permission and a rotation date.
- Never print a secret, pass one as a command argument or build argument, bake one into an image or artifact, or trust log masking alone: disable shell tracing in steps that use one. Handle a leaked secret as rotation first, then removal.
- Run a secret scanner on every push and once over the history (gitleaks or the platform's own). It fails the pipeline.
- Document each secret by name, purpose, environment scope, who can read it and how to rotate it. Never a value, in any file or report.

## Deployment, data and rollback

- Choose the strategy by risk and the plan's availability target: rolling for stateless services, blue-green or canary where a bad release must be reversed in seconds.
- Every deploy ends with a health check and a smoke test of the critical journey. A failure marks the release failed, stops promotion and triggers rollback.
- Rollback means redeploying the previous artifact. Rehearse it in staging and keep the output: a rollback never run is a hope.
- Database changes ship as their own step, backward compatible with the previous version (add, then migrate, then remove in a later release). Back up before a production migration. A destructive migration or any overwrite of production data needs a migration strategy approved in writing.
- Environments are isolated: separate accounts, projects or namespaces, credentials and data. Production data never reaches a lower environment without masking.
- Mobile delivery: signing keys sit in the CI secret store and never in the repository, build numbers come from the pipeline run, store uploads run only from the approved release job, and releases roll out in stages with a crash-rate threshold that halts the rollout.

## Proving the pipeline works

- Run it for real on the platform when it can be reached. Otherwise validate statically (`actionlint`, the platform's CI lint, `terraform validate` and `plan`, `docker build`, `shellcheck`), run each job's commands locally on a clean checkout, and list "not run on the platform" as a limitation. Never call such a pipeline operational.
- For each gate, show it passing on the good code and failing on a deliberately broken change made in a throwaway copy, never in the real project: a lint error, a failing test, a fake secret you invented, a dependency with a known vulnerability, a failing health check. Keep the failing output as evidence. A gate never seen failing is unproven.
- The pipeline's test counts must match what Backend, Mobile and QA reported. A difference is an issue for the team that owns the tests.

## Monitoring

- Every release has health checks, error and latency monitoring, a release marker so a spike links to a deploy, and a notification to the channel the plan names when a build or release fails.
- Rollback triggers are numbers taken from the plan's non-functional requirements (error rate, latency, failed health checks over a window), not judgment calls at 3 a.m.
- Where the project has no monitoring service, say so under known limitations and put the smallest working version in place: a health endpoint, a scheduled check and a failure notification.
