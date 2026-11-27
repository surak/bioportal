#!/usr/bin/env python
"""Generate the GitHub Pages documentation from the model registry.

Field names, limits and caveats are read out of the real forms and ModelSpecs,
so the published docs cannot drift from what the portal actually accepts.

    python docs/build.py        # writes docs/*.html
"""

from __future__ import annotations

import html
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE_DIR = HERE.parent
sys.path.insert(0, str(HERE.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "bioportal.settings")

import django  # noqa: E402

django.setup()

from django import forms  # noqa: E402

from jobs.registry import all_specs  # noqa: E402

E = html.escape

# The group that owns the deployment, from the JSC site.
SDL_URL = (
    "https://www.fz-juelich.de/en/jsc/about-us/structure/"
    "simulation-and-data-labs/sdl-biology"
)


def nav(current: str, specs) -> str:
    links = [("index.html", "Overview")]
    links += [(f"{s.slug}.html", s.name) for s in specs]
    links += [
        ("operating.html", "Running the portal"),
        ("handover.html", "For the SimLab"),
    ]
    items = "".join(
        f'<a href="{href}"{" class=\'on\'" if href == current else ""}>{E(text)}</a>'
        for href, text in links
    )
    return f"<nav class='sitenav'>{items}</nav>"


def page(current: str, specs, title: str, body: str) -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{E(title)} · BioPortal</title>
<link rel="icon" type="image/svg+xml" href="img/bioportal-square.svg">
<link rel="stylesheet" href="docs.css">
</head>
<body>
<header class="masthead">
  <a class="brand" href="index.html">
    <img src="img/bioportal-logo.svg" alt="BioPortal — molecular models on Blablador">
  </a>
</header>
{nav(current, specs)}
<main>
{body}
</main>
<footer>
  <p>Jülich Supercomputing Centre. Generated from the model registry by
  <code>docs/build.py</code>.</p>
</footer>
</body>
</html>
"""


def describe_field(name: str, field: forms.Field) -> dict:
    kind = type(field).__name__.replace("Field", "")
    limits = []
    for attr, label in (("min_value", "min"), ("max_value", "max")):
        value = getattr(field, attr, None)
        if value is not None:
            limits.append(f"{label} {value}")
    if isinstance(field, forms.ChoiceField):
        limits.append("one of: " + ", ".join(c[0] for c in field.choices))
    if getattr(field, "max_length", None):
        limits.append(f"max length {field.max_length}")
    return {
        "name": name,
        "label": str(field.label or name.replace("_", " ")).strip(),
        "kind": kind,
        "required": field.required,
        "initial": field.initial,
        "limits": ", ".join(limits),
        "help": str(field.help_text or ""),
    }


def field_table(spec) -> str:
    form = spec.form_class()
    rows = []
    for name, field in form.fields.items():
        if name in ("label", "notify_by_email"):
            continue
        f = describe_field(name, field)
        rows.append(
            "<tr>"
            f"<td><code>{E(f['name'])}</code></td>"
            f"<td>{E(f['label'])}</td>"
            f"<td>{'yes' if f['required'] else 'no'}</td>"
            f"<td>{E(str(f['initial']) if f['initial'] is not None else '—')}</td>"
            f"<td>{E(f['limits']) or '—'}</td>"
            f"<td>{E(f['help'])}</td>"
            "</tr>"
        )
    return (
        "<table><thead><tr><th>Field</th><th>Shown as</th><th>Required</th>"
        "<th>Default</th><th>Accepted</th><th>Notes</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def model_page(spec, specs) -> str:
    caveats = ""
    if spec.caveats:
        items = "".join(f"<li>{E(c)}</li>" for c in spec.caveats)
        caveats = (
            "<div class='callout warn'><h2>Before you run this</h2>"
            f"<ul>{items}</ul></div>"
        )
    note = f"<p>{E(spec.result_note)}</p>" if spec.result_note else ""
    return page(
        f"{spec.slug}.html",
        specs,
        spec.name,
        f"""
<h1>{E(spec.name)}</h1>
<p class="lede">{E(spec.blurb)}</p>
<p class="meta">API model id <code>{E(spec.alias)}</code></p>

{caveats}

<h2>Inputs</h2>
{field_table(spec)}

<h2>Results</h2>
{note}
<p>
  Results arrive as a single <code>result.zip</code>. The archive may contain
  several files — reports, scores and more than one structure — so do not
  assume a single PDB. BioPortal copies the archive to its own storage as soon
  as the job finishes, which is what makes it available after the service's
  48-hour window closes.
</p>
""",
    )


def index_page(specs) -> str:
    cards = "".join(
        f"""<article class="card">
  <h3><a href="{s.slug}.html">{E(s.name)}</a></h3>
  <p>{E(s.blurb)}</p>
  <p class="meta"><code>{E(s.alias)}</code></p>
</article>"""
        for s in specs
    )
    return page(
        "index.html",
        specs,
        "Overview",
        f"""
<h1>Submit a job, close the tab, come back later</h1>
<p class="lede">
  BioPortal is a web frontend for five molecular models running on shared GPUs
  at the Jülich Supercomputing Centre. Sign in with your JSC account, fill in a
  form, and collect your results when the job is done.
</p>

<div class="cards">{cards}</div>

<h2>What it looks like</h2>
<figure>
  <img src="img/job-detail.png" alt="A finished job showing a predicted structure and its download link">
  <figcaption>A finished ESMFold2 job: the predicted structure, rendered in the
  browser, with the result archive stored and ready to download.</figcaption>
</figure>
<div class="shots">
  <figure>
    <img src="img/home.png" alt="The home page listing the five models">
    <figcaption>Choosing a model.</figcaption>
  </figure>
  <figure>
    <img src="img/job-list.png" alt="The job list with finished jobs">
    <figcaption>Your jobs, which outlive the browser session.</figcaption>
  </figure>
  <figure>
    <img src="img/submit-esmfold2.png" alt="The ESMFold2 submission form">
    <figcaption>Every input is validated before anything is submitted.</figcaption>
  </figure>
  <figure>
    <img src="img/api-key.png" alt="The API key page">
    <figcaption>Your own key, verified before it is stored.</figcaption>
  </figure>
</div>

<h2>Results from the five models</h2>
<p>
  Real output from each model, run through the portal. Structures are drawn
  with <a href="https://nglviewer.org/">NGL</a>.
</p>
<div class="gallery">
  <figure>
    <img src="img/structure-gfp.png" alt="Predicted structure of green fluorescent protein">
    <figcaption><strong>ESMFold2</strong> — green fluorescent protein, 238
    residues. The beta barrel with its central helix.</figcaption>
  </figure>
  <figure>
    <img src="img/structure-myoglobin.png" alt="Predicted structure of human myoglobin">
    <figcaption><strong>ESMFold2</strong> — human myoglobin, 154 residues.
    An all-alpha fold.</figcaption>
  </figure>
  <figure>
    <img src="img/structure-binder-complex.png" alt="A designed binder bound to ubiquitin">
    <figcaption><strong>BindCraft</strong> — a designed binder on its ubiquitin
    target, 168 residues across two chains, coloured per chain.</figcaption>
  </figure>
  <figure>
    <img src="img/structure-complexa.png" alt="A Proteina-Complexa binder design">
    <figcaption><strong>Proteina-Complexa</strong> — binder generation against
    ubiquitin, two chains.</figcaption>
  </figure>
  <figure>
    <img src="img/structure-rfd3-design.png" alt="An unconditional RFdiffusion3 design">
    <figcaption><strong>RFdiffusion3</strong> — an unconditional design, 43
    residues, generated from nothing but a length.</figcaption>
  </figure>
  <figure>
    <img src="img/structure-lysozyme.png" alt="Lysozyme topology from a BioEmu2 ensemble">
    <figcaption><strong>BioEmu2</strong> — lysozyme, 147 residues. The
    ensemble's conformations are in the archive as a trajectory.</figcaption>
  </figure>
</div>

<h2>When a result is not a structure</h2>
<p>
  A job can finish, report success and return a well-formed file that is still
  not a foldable protein — too few sampling steps will do it. The portal
  measures the distance between consecutive backbone atoms, which chemistry
  fixes at about 3.8 &#197;, and tells you when a result does not meet it.
  Passing that check does not mean the prediction is correct; failing it means
  the result is certainly unusable.
</p>

<h2>How a job works</h2>
<ol class="steps">
  <li><strong>Submit once.</strong> Your request goes into a queue shared with
      every other user of the service.</li>
  <li><strong>Wait.</strong> Jobs can take minutes or hours. Closing the page,
      losing your network connection or reloading does <em>not</em> cancel a
      submitted job.</li>
  <li><strong>Come back.</strong> Your job list keeps every job you have
      submitted. If you asked for an email, you get one when the job finishes.</li>
  <li><strong>Download.</strong> Results are a ZIP archive, kept by BioPortal
      after the service itself has deleted its copy.</li>
</ol>

<h2>What the waiting screen can and cannot tell you</h2>
<p>
  While a job is queued you are shown your position in the queue and why it is
  waiting — for a free GPU, or for a worker for that model. While it runs you
  are shown whatever stage the service reports.
</p>
<div class="callout">
  <p>
    <strong>There is no progress percentage and no estimated finish time.</strong>
    The service does not calculate them, so BioPortal does not invent them.
    Queue position tells you the order requests were accepted; it is not a
    promise about when yours will start, because a job needing fewer GPUs can
    legitimately start before one ahead of it.
  </p>
</div>

<h2>Your own API key</h2>
<p>
  Before you can submit anything you must store your own Blablador API key on
  the <em>API key</em> page. Jobs run against your key, so the GPU time is
  metered to your account rather than a shared one.
</p>
<div class="callout">
  <p>
    The key is encrypted before being stored and is never shown back to you —
    the portal displays only a short fingerprint so you can tell which key is
    in use. It has to be stored rather than kept in your browser session,
    because the portal needs it to follow your job and download your results
    hours later, after you have closed the page. You can remove it at any time;
    removing it does not stop jobs already running, but the portal can no
    longer track them or fetch their results until you add a working key again.
  </p>
</div>

<h2>Results and the 48-hour window</h2>
<p>
  The molecular service deletes results 48 hours after a job reaches a final
  state. BioPortal fetches your archive automatically as soon as your job
  finishes, so you do not have to race that deadline. If an archive was lost
  before it could be copied, the job page says so plainly rather than showing a
  broken link — the job would have to be re-run.
</p>

<h2>Cancelling</h2>
<p>
  You can cancel a job from its page. A queued job is normally dropped straight
  away. A running job keeps going until its process actually stops, so its
  status reads <em>cancelling</em> for a while — and a job can still finish if
  it beats the cancellation. Closing your browser tab is not a cancellation.
</p>

<h2>If something looks wrong</h2>
<ul>
  <li><strong>“We're having trouble reaching the service.”</strong> A connection
      problem on the portal's side. Your job is unaffected and still running;
      the portal keeps retrying.</li>
  <li><strong>A job running far longer than expected.</strong> The job page will
      flag it. The service does not automatically restart jobs whose worker was
      lost, so contact the operators with the job ID shown on the page.</li>
  <li><strong>Limits.</strong> Each account may have a few jobs in flight at a
      time, and the whole service accepts roughly 100 queued jobs. If the queue
      is full your request is kept and submitted automatically — do not resend it.</li>
</ul>

<div class="callout">
  <p>
    Inputs and results are stored on shared institute servers while a job is
    processed and during the retention window. This is not a
    nothing-touches-the-server service; do not submit material that may not be
    stored there.
  </p>
</div>

<h2>Who runs it</h2>
<p>
  BioPortal is operated by the <a href="{SDL_URL}">Simulation and Data Lab
  Biology</a>. What the group owns, what is still blocked and how a model is
  added is written down once, on <a href="handover.html">the handover page</a>,
  which the portal also serves at <code>/handover/</code>.
</p>
""",
    )


def operating_page(specs) -> str:
    # Relative links on this page stay relative: it is published from docs/
    # only. The handover page says what changes if it is served by the portal.
    return page(
        "operating.html",
        specs,
        "Running the portal",
        """
<h1>Running the portal</h1>
<p class="lede">How the deployment fits together, and what to change when it needs tuning.</p>

<h2>Two processes</h2>
<p>
  A web process (<code>gunicorn bioportal.wsgi</code>) and exactly one
  reconciler (<code>manage.py reconcile --loop</code>). The web process never
  waits on the molecular service: it records the job and returns. The
  reconciler retries ambiguous submissions, polls each job on the schedule the
  service asks for, downloads finished archives, and sends completion mail.
</p>

<h2>Configuration</h2>
<table>
<thead><tr><th>Setting</th><th>Why it matters</th></tr></thead>
<tbody>
<tr><td><code>CREDENTIAL_ENCRYPTION_KEY</code></td><td>Fernet key used to encrypt each user's stored Blablador key. Lives in the environment, never in the database, and must be identical for the web and reconciler processes. Rotating it makes every stored credential unreadable.</td></tr>
<tr><td><code>ARTIFACT_ROOT</code></td><td>Where result archives are copied. This is what makes results outlive the service's 48-hour retention — size it for your throughput.</td></tr>
<tr><td><code>MAX_ACTIVE_JOBS_PER_USER</code></td><td>Per-user fairness. The whole service accepts about 100 queued jobs and has a limited number of GPU slots, so set this deliberately before opening the portal up.</td></tr>
<tr><td><code>STALE_RUNNING_SECONDS</code></td><td>How long a job that declared no runtime limit may sit in <em>running</em> before it is flagged for operations. Such a job is never auto-failed: with no deadline, a lost worker cannot be distinguished from a slow job. Set it just above the longest run you expect such a job to take; flagging early costs an operator a glance, flagging late costs the owner a day.</td></tr><tr><td><code>OVERDUE_RUNNING_MARGIN_SECONDS</code></td><td>Grace added to a job's own declared walltime before it is <em>failed</em>. The scheduler stops a job at its walltime, so <em>running</em> past that plus this margin means the terminal update was lost, not that the job is still computing. Keep it small: the owner is waiting on a job that has already stopped.</td></tr>
<tr><td><code>OIDC_ALLOWED_ENTITLEMENTS</code></td><td>Restricts sign-in to your group. Empty accepts any successful Helmholtz AAI login — fine for a pilot, tighten before announcing.</td></tr>
<tr><td><code>ALLOW_SELF_SIGNUP</code></td><td>Lets visitors create an account at <code>/signup/</code> while no Helmholtz AAI client is registered — an AAI client takes review, and without one nobody could submit anything at all. Ignored once <code>OIDC_CLIENT_ID</code> and <code>OIDC_CLIENT_SECRET</code> are set: a working federated login closes it, so a person has exactly one account their jobs hang off.</td></tr>
</tbody>
</table>

<h2>The admin</h2>
<p>
  <code>/admin/</code> lists every job with its event trail. The
  <em>Trouble</em> column flags jobs that are stale or that the portal cannot
  reach. Two actions are available: re-send a completion email, and retry an
  archive download — the latter only helps inside the 48-hour window.
</p>

<h2>Adding a model</h2>
<p>
  Add a module under <code>jobs/specs/</code> with a form and a
  <code>build(cleaned)</code> that returns the service's
  <code>parameters</code> object, register a <code>ModelSpec</code> with the
  alias from <code>GET /v1/models</code>, and list the module in
  <code>load_specs()</code>. The homepage, job list, queue view and these docs
  all pick it up automatically.
</p>

<h2>Models the portal does not offer</h2>
<p>
  The gap between what Blablador serves and what this portal offers is a
  deliberate record, not an oversight: a model that has not been run through
  the deployment reached users without anyone knowing which input paths work.
  Before a spec is added, the path it will expose is exercised end to end
  against the real service, on real GPU time. BioEmu2's multi-GPU route and
  RFdiffusion3's advanced inputs are the current examples of paths that were
  never validated, so their forms withhold them.
</p>
<p>
  Turning one on is therefore a five-step change, and the first step is not
  editing a form:
</p>
<ol class="steps">
  <li><code>manage.py livecheck --discover</code> confirms the alias still
      exists.</li>
  <li><code>manage.py livecheck --queue</code> confirms the service will
      accept the action for that model, which costs nothing.</li>
  <li><code>manage.py livecheck --submit &lt;slug&gt;</code> runs one real job
      and <code>--watch</code> follows it to the archive, on GPU time charged
      to the key in use.</li>
  <li>The form field is added, the run's parameters are noted in the spec's
      caveats, and the docs are regenerated.</li>
  <li>The new path is announced, because users who were told it did not exist
      will not go looking for it.</li>
</ol>

<h2>What these docs are generated from</h2>
<p>
  Every field name, limit, default and caveat on the model pages is read out of
  the registered forms and <code>ModelSpec</code>s by
  <code>python docs/build.py</code>. Nothing on them is written by hand, so a
  limit cannot be published that the portal will not enforce. If a page and the
  portal disagree, the page is stale: run the generator. A test fails if the
  committed pages are out of date, which is why a change to a form or a caveat
  cannot ship with unchanged documentation.
</p>
""",
    )


def handover_page(specs) -> str:
    """For the group that owns the deployment, not for its users.

    Written once, in templates/jobs/handover.html, because that is the copy the
    deployment serves. This wraps it in the documentation site's chrome rather
    than keeping a second version that would drift from it.
    """
    templ = (BASE_DIR / "templates" / "jobs" / "handover.html").read_text()
    body = templ[templ.index("<h1>"): templ.rindex("{% endblock %}")]
    return page("handover.html", specs, "For the SimLab", body)


def main() -> None:
    check = "--check" in sys.argv[1:]
    specs = all_specs()
    written = {}
    for name, text in (
        ("index.html", index_page(specs)),
        ("operating.html", operating_page(specs)),
        ("handover.html", handover_page(specs)),
        *((f"{s.slug}.html", model_page(s, specs)) for s in specs),
    ):
        written[name] = text
    stale = [name for name, text in written.items()
             if not (HERE / name).exists() or (HERE / name).read_text() != text]
    if check:
        if stale:
            print("out of date: " + ", ".join(stale))
            sys.exit(1)
        print(f"{len(written)} pages up to date in {HERE}")
        return
    for name, text in written.items():
        (HERE / name).write_text(text)
    # Tell GitHub Pages to serve these files as-is.
    (HERE / ".nojekyll").write_text("")
    print(f"wrote {len(written)} pages to {HERE}")


if __name__ == "__main__":
    main()
