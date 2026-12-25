from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError


class Partner(models.Model):
    _inherit = 'res.partner'

    def write(self, vals):
        if vals.get('company_id') and self.env['gt.course.credential'].sudo().search_count([
            ('partner_id', 'in', self.ids), ('company_id', '!=', vals['company_id']),
        ], limit=1):
            raise ValidationError(_("Keep this learner shared or in the credential's issuer company."))
        return super().write(vals)


class Credential(models.Model):
    _name = 'gt.course.credential'
    _description = 'Course Credential'
    _rec_name = 'partner_id'
    _check_company_auto = True

    company_id = fields.Many2one('res.company', required=True, ondelete='restrict', index=True)
    channel_id = fields.Many2one('slide.channel', 'Course', required=True, ondelete='restrict', index=True)
    partner_id = fields.Many2one('res.partner', 'Learner', required=True, ondelete='restrict', check_company=True)
    enrollment_id = fields.Many2one('slide.channel.partner', required=True, ondelete='restrict', index=True)
    certificate_ids = fields.One2many('gt.course.certificate', 'credential_id', copy=False)
    active_certificate_id = fields.Many2one('gt.course.certificate', ondelete='restrict', check_company=True, copy=False)
    certificate_count = fields.Integer(compute='_compute_count')

    _identity = models.Constraint('UNIQUE(company_id, channel_id, partner_id)', 'This credential already exists.')

    @api.depends('certificate_ids')
    def _compute_count(self):
        for credential in self:
            credential.certificate_count = len(credential.certificate_ids)

    @api.constrains('active_certificate_id')
    def _check_current(self):
        for credential in self:
            current = credential.active_certificate_id
            if current and (current.credential_id != credential or current.state != 'issued'):
                raise ValidationError(_("Select an issued revision of this credential."))

    @api.model_create_multi
    def create(self, vals_list):
        self.check_access('create')
        keys = {'company_id', 'channel_id', 'partner_id', 'enrollment_id'}
        if any(set(vals) != keys or not all(vals.values()) for vals in vals_list):
            raise AccessError(_("Provide only the four credential identity fields."))
        members = self.env['slide.channel.partner'].browse([v['enrollment_id'] for v in vals_list])
        results = members._certificate_eligibility()
        for vals, member in zip(vals_list, members):
            result = results[member.id]
            if not result['can_issue'] or (vals['company_id'], vals['channel_id'], vals['partner_id']) != (
                result['company_id'], member.channel_id.id, member.partner_id.id
            ):
                raise ValidationError(_("The credential must match an eligible enrollment and its issuer."))
        clean = self.with_context({}, allowed_company_ids=self.env.companies.ids)
        return super(Credential, clean).create(vals_list).with_env(self.env)

    def write(self, vals):
        raise AccessError(_("Credential identities are immutable."))

    def copy(self, default=None):
        raise AccessError(_("Credentials cannot be copied."))

    @api.ondelete(at_uninstall=False)
    def _prevent_removal(self):
        raise AccessError(_("Credential history cannot be deleted."))
