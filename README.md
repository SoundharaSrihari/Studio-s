### Workflow Studio

Build ERPNext Workflows by listing **stages in order** and the **role responsible** for each. The
states, transitions, actions and `docstatus` rules are generated for you and written to the
native `Workflow` DocType.

Open it at **`/desk/workflow-studio`** (System Manager). Open an existing workflow at
`/desk/workflow-studio/<Workflow Name>`.

---

### Architecture

```
 Page (JS/CSS)                         workflow_builder.py
 ┌──────────────────────────┐   xcall   ┌────────────────────────────────────┐
 │ header · stage cards ·   │ ────────► │ get_bootstrap / get_doctype_info   │
 │ toggles                  │           │ preview_workflow  ── compile ──┐   │
 │ live flow  ◄─────────────│ ◄──────── │ save_workflow     ── compile ──┤   │
 │ rules preview            │  states,  │ load_workflow                  │   │
 └──────────────────────────┘ transitions└──────────────────────────────┬─┘   │
                                         compile_workflow() (pure) ◄────┘     │
                                         → Workflow State / Action Master     │
                                         → Workflow (states + transitions) ◄──┘
```

* **One compiler, used twice.** The page never builds rules itself: every edit calls
  `preview_workflow` (debounced) and draws whatever `compile_workflow` returns, and
  `save_workflow` writes the result of that same function. So the preview is exactly what gets saved.
* The page is a standard Frappe Page. It has no build step: the JS and CSS load straight from the page folder.

| File | Purpose |
|---|---|
| `workflow_studio/workflow_builder.py` | Compiler + whitelisted endpoints |
| `workflow_studio/workflow_studio/page/workflow_studio/workflow_studio.json` | Page record (route `workflow-studio`, role System Manager) |
| `…/workflow_studio.js` | UI: stage cards, combobox, drag/drop (Frappe's bundled SortableJS), FLIP reorder animation, live flow, rules tables |
| `…/workflow_studio.css` | Styling on Frappe's theme tokens (`--surface-*`, `--ink-*`, `--outline-*`), so light and dark mode both follow the desk |
| `workflow_studio/tests/test_workflow_builder.py` | Compiler + save/update/load integration tests |

### Endpoints (`workflow_studio.workflow_builder.*`)

| Method | What it does |
|---|---|
| `get_bootstrap()` | DocTypes (with `is_submittable`), roles, workflow states, existing workflows |
| `get_doctype_info(doctype, workflow_name=None)` | Submittable flag, other active workflows, suggested name |
| `preview_workflow(config)` | Compiles without writing; returns `{ok, errors[], states, transitions, masters, deactivates}` |
| `save_workflow(config)` (POST) | Creates missing masters, deactivates other active workflows, creates/updates/renames the Workflow |
| `load_workflow(name)` | Reads a Workflow back into stages; `simplified: true` if it has rules this model can't express |

`config` = `{workflow_name, original_name?, document_type, is_active, allow_rejection, allow_cancellation, stages: [{name, role}]}`

### Generation rules

Stages `S0…Sn-1`, roles `R0…Rn-1`. `Ri` edits `Si` and moves the document out of it. The final
role owns the approved document.

| | Rule |
|---|---|
| docstatus (submittable) | `S0…Sn-2 = 0`, `Sn-1 = 1`, `Rejected = 0`, `Cancelled = 2` |
| docstatus (non-submittable) | every state `0`; no `Cancelled` state, even if requested |
| Forward | `Si → Si+1`, allowed `Ri`, action *Submit for Approval* out of the first stage, otherwise *Approve* |
| Reject | `Si → Rejected` by `Ri` for every **review** stage (`0 < i < n-1`) |
| Reopen | `Rejected → S0` by `R0`, `allow_self_approval = 1` |
| Cancel | `Sn-1 → Cancelled` by `Rn-1` (submittable only) |
| Never | Submitted → Draft, Draft → Cancelled, or any transition out of Cancelled (checked again before save) |
| Masters | Missing **Workflow State** records are created with style Inverse for the first stage, Warning for review stages, Success for the final stage and Danger for Rejected/Cancelled. Missing **Workflow Action Master** records are created too |
| Applies to | Optional **conditions** (`field` / operator / `value`, all must hold) and a **priority**, written to the Workflow's own *Conditions* table and *Priority* field, exactly as Frappe's condition-based workflows. The highest-priority active workflow whose conditions match governs a document |
| Publish | Without conditions: other active catch-all workflows on the DocType are deactivated (Frappe's `set_active`); conditional ones stay active. With conditions: nothing is deactivated. Two active workflows at the same priority that could match the same document are refused before saving |
| Edit | `states` and `transitions` are cleared and rebuilt, so no stale rows survive. Renaming uses `rename_doc`. Old visual-builder layout data (`workflow_data`) is cleared |

**Deliberate deviations from a literal "self-approval = 0 everywhere" rule**
* The first hand-off (*Submit for Approval*) has `allow_self_approval = 1`. Frappe applies that
  flag against the **document owner** (`frappe.model.workflow.has_approval_access`), so with 0
  nobody could submit a draft they created themselves. Real approvals keep `0`.
* With only two stages, the single transition *is* the approval, so it stays `0`.
* *Reject* is offered only from review stages. The first stage has nothing to reject, and the
  final stage is approved (for submittable DocTypes a Submitted → Draft transition is illegal anyway). With two stages there is no Rejected state, and the page says so.

### Setup

```bash
cd ~/erpnext-develop                      # your bench
bench get-app <repo-url> --branch develop  # or copy the app into apps/workflow_studio
bench --site erpnext.localhost install-app workflow_studio
bench --site erpnext.localhost clear-cache
```

Then open `http://erpnext.localhost:8002/desk/workflow-studio`.

### Try it

**Purchase Order (submittable)**
1. Target DocType → *Purchase Order*. The name auto-fills to *Purchase Order Approval*.
2. Stages: *Draft* / Purchase User → *Manager Review* / Purchase Manager → *Finance Approval* /
   Accounts User → *Approved* / Accounts Manager.
3. Keep both toggles on, then **Save**. Open a new Purchase Order: as a Purchase User you'll see
   *Submit for Approval*. As a Purchase Manager (a different user) you'll see *Approve* and *Reject*.
   Reaching *Approved* submits the PO (docstatus 1), and the Accounts Manager can then *Cancel* it (docstatus 2).

**Leave Application** (needs the HRMS app). The same flow works, e.g. *Applied* / Employee →
*Leave Approval* / Leave Approver → *Approved* / HR Manager.

**Non-submittable** (e.g. *ToDo*, *Lead*). The cancellation toggle disappears and every state is docstatus 0.

### Tests

```bash
bench --site erpnext.localhost set-config allow_tests true
bench --site erpnext.localhost run-tests --app workflow_studio
```

### License

mit
