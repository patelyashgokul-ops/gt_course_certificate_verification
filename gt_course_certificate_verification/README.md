# Course Certificate Verification

Phase 1 adds a private register and qualification review to Odoo 20 Community eLearning.
There is no public lookup, issuance, delivery, PDF, revocation or replacement operation.

## Configuration

1. Assign Course Certificates access to internal staff. Certificate Officer adds read access to policy-scoped native records and permits creation of validated identities and first drafts. Certificate Manager also inherits native eLearning Officer, including its website editor rights. Native course write permissions still apply. Assign native eLearning Manager separately for administration of other authors' courses.
2. Under eLearning → Configuration → Certificate Settings, select a website in an active company. The display name applies to that company and falls back to the native company name when empty. Branding uses the company logo. Set the trusted origin to the canonical lowercase HTTPS origin of that site, without credentials, path, query, fragment or trailing slash. Only development on literal localhost may use HTTP, for example `http://localhost:8069`. Never derive links from request headers.
3. On the course's Certificates tab choose an explicit issuer, website and title. A website-specific course uses its own website. A shared course has one issuing company and one verification site. A fixed term must be positive. Lifetime ignores the duration. Automatic and manual are policy choices only.
4. Open Certificates → Eligible Students to evaluate native attendees again. The list is a point-in-time selection. Reopen after changes. All Certificates shows revisions. Open a credential from the form to see its history.

## Evidence and preservation

The service treats active native enrollment, completed status and a completion timestamp as authoritative. Assessment mode also requires every active published certification lesson to have an active scored certification and a completed non-test pass linked to the same lesson, membership, learner and survey. A later invalid configuration blocks new candidates. It never revises history. Native administrators retain responsibility for native progress and survey data.

A credential reserves one company/course/learner identity. Only eligible enrollments can be reserved. Draft creation accepts just the credential ID and checks eligibility again. No draft has a public identity. All revisions, including drafts, are retained. Restrictive foreign keys protect sources from deletion, including cascading deletion. Archive enrollments instead. Courses with credentials cannot switch issuers. No user-facing transition or cleanup bypass exists.

References and verification digests are globally unique when assigned. Only a digest is reserved for storage, inaccessible to non-superusers. Later issuance must generate a high-entropy token, capture authoritative snapshots including the exact origin and issuer timezone, require an individual authorization for full disclosure, and revalidate under concurrency control. A configured full-name policy alone grants no disclosure. Use private lifecycle methods with explicit authorization. A prior non-draft revision always excludes first issuance. Effective expiry begins the day after the inclusive expiry date in the recorded timezone.

## Verified source integration

- Odoo Community 20.0, revision `296f75f32e96875088f17b95bc6ae31032cef3b1`. The checkout uses `security/ir.access.csv` with group grants and global company domains. ORM `check_access(operation)` enforces both. Constraints run elevated in this revision, so authorization runs in caller context.
- `website_slides/models/slide_channel_partner.py` stores `member_status` and `completion_date` via `_compute_completion_date`. Native `_recompute_completion()` updates status and calls `_post_completion_update_hook(completed=True)`. No hook is overridden. `slide.channel._action_add_members` and `slide.slide._action_mark_completed` drive fixtures.
- `website_slides_survey/models/slide_slide.py` links certifications through `slide.slide.survey_id` and computes `slide.slide.partner.survey_scoring_success`. The addon checks `survey.user_input.slide_partner_id`, `slide_id`, `partner_id`, `survey_id`, `state`, `test_entry` and `scoring_success`. Native survey scoring compares the calculated percentage with the survey threshold. The direct survey dependency documents this usage.
- `slide.channel.website_id` comes from the website mixin. There is no native channel issuer field. Base `website.company_id` is required. `res.company.logo` uses the company partner image. Settings delegate only three validated fields after company checks.
- Native `mail.thread` provides tracking. Odoo base `ir.actions.report._render_qweb_pdf(self, report_ref, res_ids=None, data=None)` is available for a later phase. No report is registered here.
