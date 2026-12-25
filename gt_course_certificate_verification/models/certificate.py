from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from odoo import _, api, fields, models
from odoo.fields import Domain
from odoo.exceptions import AccessError, ValidationError

from .policy import PRIVACY, QUALIFICATIONS

STATES = [('draft', 'Draft'), ('issued', 'Issued'), ('revoked', 'Revoked'), ('superseded', 'Superseded')]


def issuer_today(tz, now):
    return now.astimezone(ZoneInfo(tz or 'UTC')).date()


def effective_status(state, expiry, tz, now):
    if state != 'issued':
        return state
    return 'expired' if expiry and expiry < issuer_today(tz, now) else 'valid'


class Certificate(models.Model):
    _name = 'gt.course.certificate'
    _inherit = ['mail.thread']
    _description = 'Course Certificate'
    _order = 'create_date desc, id desc'
    _check_company_auto = True

    name = fields.Char('Certificate reference', copy=False)
    credential_id = fields.Many2one('gt.course.credential', required=True, ondelete='restrict', check_company=True)
    company_id = fields.Many2one('res.company', required=True, ondelete='restrict', index=True)
    channel_id = fields.Many2one(related='credential_id.channel_id', store=True, ondelete='restrict')
    partner_id = fields.Many2one(related='credential_id.partner_id', store=True, ondelete='restrict')
    enrollment_id = fields.Many2one(related='credential_id.enrollment_id', store=True, ondelete='restrict', index=True)
    revision_number = fields.Integer(required=True, default=1)
    supersedes_id = fields.Many2one('gt.course.certificate', 'Supersedes', check_company=True, ondelete='restrict')
    replacement_id = fields.Many2one('gt.course.certificate', 'Replacement', check_company=True, ondelete='restrict')
    website_id = fields.Many2one('website', required=True, check_company=True, ondelete='restrict')

    recipient_name_snapshot = fields.Char()
    course_name_snapshot = fields.Char()
    issuer_name_snapshot = fields.Char()
    certificate_title_snapshot = fields.Char()
    completion_date_snapshot = fields.Datetime()
    qualification_type = fields.Selection(QUALIFICATIONS)
    assessment_evidence_reference = fields.Text()
    public_recipient_display_snapshot = fields.Selection(PRIVACY, default='masked')
    disclosure_authorization_reference = fields.Char()
    verification_origin_snapshot = fields.Char()
    verification_token_digest = fields.Char(groups='.', copy=False, exportable=False)

    state = fields.Selection(STATES, default='draft', required=True, tracking=True)
    issue_datetime = fields.Datetime(tracking=True)
    expiry_date = fields.Date(tracking=True)
    issuer_timezone_snapshot = fields.Char()
    revoked_datetime = fields.Datetime(tracking=True)
    revoked_by_id = fields.Many2one('res.users', ondelete='restrict', tracking=True)
    revocation_reason = fields.Text(tracking=True)
    reissue_reason = fields.Text(tracking=True)
    issued_by_id = fields.Many2one('res.users', ondelete='restrict')
    effective_status = fields.Selection(STATES[:1] + STATES[2:] + [('expired', 'Expired'), ('valid', 'Valid')],
                                        compute='_compute_status', search='_search_status')

    _revision = models.Constraint('UNIQUE(credential_id, revision_number)', 'Revision already exists.')
    _positive = models.Constraint('CHECK(revision_number > 0)', 'Revision must be positive.')
    _reference = models.Constraint('UNIQUE(name)', 'Certificate reference already assigned.')
    _digest = models.Constraint('UNIQUE(verification_token_digest)', 'Verification identity already assigned.')
    _prior = models.Constraint('UNIQUE(supersedes_id)', 'A revision can be replaced only once.')
    _next = models.Constraint('UNIQUE(replacement_id)', 'Replacement already linked.')
    _lifecycle = models.Constraint("""
        CHECK (
            (state = 'draft' AND name IS NULL AND verification_token_digest IS NULL
             AND issue_datetime IS NULL AND issued_by_id IS NULL AND expiry_date IS NULL
             AND supersedes_id IS NULL OR
             state IN ('issued','revoked','superseded') AND name IS NOT NULL
             AND verification_token_digest IS NOT NULL AND issue_datetime IS NOT NULL
             AND issued_by_id IS NOT NULL AND issuer_timezone_snapshot IS NOT NULL
             AND verification_origin_snapshot IS NOT NULL)
            AND (state = 'revoked') = (revoked_datetime IS NOT NULL)
            AND (state = 'revoked') = (revoked_by_id IS NOT NULL)
            AND (state = 'revoked') = (revocation_reason IS NOT NULL)
            AND (state = 'superseded') = (replacement_id IS NOT NULL)
            AND replacement_id IS DISTINCT FROM id AND supersedes_id IS DISTINCT FROM id
            AND (public_recipient_display_snapshot IS DISTINCT FROM 'authorized'
                 OR NULLIF(trim(disclosure_authorization_reference), '') IS NOT NULL)
        )""", 'Inconsistent certificate lifecycle or disclosure evidence.')

    @api.constrains('credential_id', 'company_id', 'supersedes_id', 'replacement_id', 'revision_number')
    def _check_links(self):
        for version in self:
            if version.company_id != version.credential_id.company_id:
                raise ValidationError(_("Credential and certificate issuers must match."))
            for other, offset in [(version.supersedes_id, -1), (version.replacement_id, 1)]:
                if other and (other.credential_id != version.credential_id or
                              other.revision_number != version.revision_number + offset):
                    raise ValidationError(_("Replacements must be consecutive revisions of the same credential."))

    @api.depends('state', 'expiry_date', 'issuer_timezone_snapshot')
    def _compute_status(self):
        now = datetime.now(timezone.utc)
        for record in self:
            record.effective_status = effective_status(record.state, record.expiry_date,
                                                       record.issuer_timezone_snapshot, now)

    def _search_status(self, operator, value):
        if operator not in ('in', 'not in'):
            return NotImplemented
        now = datetime.now(timezone.utc)
        issued = Domain('state', '=', 'issued')
        result = Domain('state', 'in', list(set(value) & {'draft', 'revoked', 'superseded'}))
        if {'expired', 'valid'}.intersection(value):
            zones = self._read_group([('state', '=', 'issued')], ['issuer_timezone_snapshot'])
            expired = Domain.OR(
                Domain('issuer_timezone_snapshot', '=', tz) & Domain('expiry_date', '<', issuer_today(tz, now))
                for tz, in zones
            )
            if 'expired' in value:
                result |= issued & expired
            if 'valid' in value:
                result |= issued & ~expired
        return result if operator == 'in' else ~result

    @api.depends('name', 'partner_id')
    def _compute_display_name(self):
        for record in self:
            record.display_name = record.name or _("Draft for %s", record.partner_id.display_name)

    @api.model_create_multi
    def create(self, vals_list):
        self.check_access('create')
        if any(set(vals) != {'credential_id'} or not vals['credential_id'] for vals in vals_list):
            raise AccessError(_("Only a credential can be supplied when preparing a draft."))
        credentials = self.env['gt.course.credential'].browse([v['credential_id'] for v in vals_list])
        credentials.check_access('read')
        results = credentials.enrollment_id._certificate_eligibility()
        drafts = []
        for identity in credentials:
            result = results[identity.enrollment_id.id]
            if not result['can_issue'] or result['company_id'] != identity.company_id.id:
                raise ValidationError(_("Only eligible credentials can have a first draft."))
            drafts.append(dict(credential_id=identity.id, company_id=identity.company_id.id,
                               website_id=identity.channel_id.sudo().gt_website_id.id, state='draft',
                               revision_number=1, public_recipient_display_snapshot='masked'))
        clean = self.with_context({}, allowed_company_ids=self.env.companies.ids,
                                  mail_create_nosubscribe=True, mail_create_nolog=True)
        return super(Certificate, clean).create(drafts).with_env(self.env)

    def write(self, vals):
        raise AccessError(_("Certificate revisions can only change through lifecycle actions."))

    def copy(self, default=None):
        raise AccessError(_("Certificates cannot be copied."))

    @api.ondelete(at_uninstall=False)
    def _prevent_removal(self):
        raise AccessError(_("Certificate revisions cannot be deleted."))
