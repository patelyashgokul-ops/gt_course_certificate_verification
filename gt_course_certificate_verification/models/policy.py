import re

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

MANAGER = 'gt_course_certificate_verification.group_gt_certificate_manager'
OFFICER = 'gt_course_certificate_verification.group_gt_certificate_officer'
QUALIFICATIONS = [
    ('completion', 'Course completion'),
    ('assessment', 'Course completion plus required certification'),
]
PRIVACY = [('masked', 'Masked name'), ('authorized', 'Full name with individual authorization')]
LABEL = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
ORIGIN = re.compile(rf'(https?)://({LABEL}(?:\.{LABEL})*)(?::([1-9][0-9]{{0,4}}))?', re.ASCII)


def check_manager(env, companies):
    if not env.su and (not env.user.has_group(MANAGER) or companies - env.companies):
        raise AccessError(env._("Only a certificate manager in the issuer company can configure this policy."))


class Company(models.Model):
    _inherit = 'res.company'

    gt_issuer_name = fields.Char('Certificate issuer name', groups=MANAGER, copy=False)

    @api.constrains('gt_issuer_name')
    def _check_issuer(self):
        if any(c.gt_issuer_name and not c.gt_issuer_name.strip() for c in self):
            raise ValidationError(_("Enter a nonblank issuer name."))

    def write(self, vals):
        if 'gt_issuer_name' in vals:
            check_manager(self.env, self)
        return super().write(vals)


class Website(models.Model):
    _inherit = 'website'

    gt_origin = fields.Char('Trusted verification origin', groups=MANAGER, copy=False,
                            help="Use https://certificates.example.org or http://localhost:8069 for development.")
    gt_privacy = fields.Selection(PRIVACY, string='Recipient display', default='masked',
                                  required=True, groups=MANAGER, copy=False)

    @api.constrains('gt_origin', 'gt_privacy')
    def _check_origin(self):
        for site in self:
            if not site.gt_origin:
                if self.env['slide.channel'].sudo().with_context(active_test=False).search_count([
                    ('gt_enabled', '=', True), ('gt_website_id', '=', site.id),
                ], limit=1):
                    raise ValidationError(_("Disable the linked certificate policies before removing the origin."))
                continue
            match = ORIGIN.fullmatch(site.gt_origin)
            if match:
                scheme, host, port = match.groups()
                if (len(host) <= 253 and int(port or 1) <= 65535 and
                        (host == 'localhost' or (scheme == 'https' and '.' in host and host.split('.')[-1].isalpha()))):
                    continue
            raise ValidationError(_("Use a trusted HTTPS origin without a path. HTTP is limited to localhost."))

    @api.model_create_multi
    def create(self, vals_list):
        sites = super().create(vals_list)
        configured = sites.sudo().filtered(lambda s: s.gt_origin or s.gt_privacy != 'masked')
        if configured:
            check_manager(self.env, configured.company_id)
        return sites

    def write(self, vals):
        if {'gt_origin', 'gt_privacy'} & vals.keys():
            check_manager(self.env, self.company_id)
        if 'company_id' in vals:
            for site in self.sudo():
                if site.company_id.id != vals['company_id'] and (
                    site.gt_origin or site.gt_privacy != 'masked' or
                    self.env['slide.channel'].sudo().with_context(active_test=False).search_count(
                        [('gt_website_id', '=', site.id)], limit=1) or
                    self.env['gt.course.certificate'].sudo().search_count([('website_id', '=', site.id)], limit=1)
                ):
                    raise ValidationError(_("A certificate website cannot change companies."))
        return super().write(vals)


class CertificateSettings(models.TransientModel):
    _name = 'gt.certificate.settings'
    _description = 'Certificate Settings'

    website_id = fields.Many2one('website', required=True)
    company_id = fields.Many2one(related='website_id.company_id')
    logo = fields.Binary(related='company_id.logo', compute_sudo=False)
    issuer_name = fields.Char('Issuer display name')
    origin = fields.Char('Trusted verification origin', help="HTTPS origin only, for example https://verify.example.org")
    privacy = fields.Selection(PRIVACY, required=True, default='masked', string='Public recipient display')

    @api.onchange('website_id')
    def _onchange_website(self):
        site = self.website_id
        check_manager(self.env, site.company_id)
        self.issuer_name = site.company_id.gt_issuer_name
        self.origin = site.gt_origin
        self.privacy = site.gt_privacy or 'masked'

    def action_save(self):
        self.ensure_one()
        self.check_access('write')
        site = self.website_id
        site.check_access('read')
        check_manager(self.env, site.company_id)
        # Only these three settings are delegated, never general website/company writes.
        site.sudo().write({'gt_origin': self.origin, 'gt_privacy': self.privacy})
        site.company_id.sudo().write({'gt_issuer_name': self.issuer_name})
        return {'type': 'ir.actions.act_window_close'}


class Channel(models.Model):
    _inherit = 'slide.channel'

    gt_enabled = fields.Boolean('Enable verifiable certificates', groups=MANAGER, copy=False)
    gt_mode = fields.Selection([('auto', 'Automatic'), ('manual', 'Authorized manual')],
                               string='Issuance', default='manual', groups=MANAGER, copy=False)
    gt_qualification = fields.Selection(QUALIFICATIONS, string='Eligibility', default='completion',
                                        groups=MANAGER, copy=False)
    gt_company_id = fields.Many2one('res.company', 'Issuer company', groups=MANAGER, copy=False, ondelete='restrict')
    gt_website_id = fields.Many2one('website', 'Verification website', groups=MANAGER, copy=False, ondelete='restrict')
    gt_validity = fields.Selection([('lifetime', 'Lifetime'), ('fixed', 'Fixed duration')],
                                   string='Validity', default='lifetime', groups=MANAGER, copy=False)
    gt_months = fields.Integer('Duration in months', groups=MANAGER, copy=False)
    gt_title = fields.Char('Certificate title', groups=MANAGER, copy=False)
    gt_signatory = fields.Char('Approved signatory', groups=MANAGER, copy=False)

    def _required_certifications(self):
        return self.env['slide.slide'].with_context(active_test=True).search([
            ('channel_id', 'in', self.ids), ('slide_category', '=', 'certification'),
            ('is_category', '=', False), ('is_published', '=', True),
        ]).grouped('channel_id')

    def _policy_error(self, slides):
        self.ensure_one()
        site = self.gt_website_id
        if not self.gt_company_id or not site or not site.gt_origin or site.company_id != self.gt_company_id:
            return _("Select an issuer and a configured verification website owned by that issuer.")
        if self.website_id and self.website_id != site:
            return _("Use the course website for verification.")
        if not (self.gt_title or '').strip() or not self.gt_mode or not self.gt_qualification or not self.gt_validity:
            return _("Complete the certificate title, issuance, eligibility and validity settings.")
        if self.gt_validity == 'fixed' and self.gt_months <= 0:
            return _("Fixed validity requires a positive number of months.")
        if self.gt_qualification == 'assessment' and (
            not slides or any(not s.survey_id.active or not s.survey_id.certification or
                              s.survey_id.scoring_type == 'no_scoring' for s in slides)
        ):
            return _("Publish at least one certification lesson and use active, scored certifications throughout.")
        return False

    @api.constrains('gt_enabled', 'gt_mode', 'gt_qualification', 'gt_company_id', 'gt_website_id',
                    'gt_validity', 'gt_months', 'gt_title', 'gt_signatory')
    def _check_policy(self):
        enabled = self.sudo().filtered('gt_enabled')
        requirements = enabled._required_certifications() if enabled else {}
        for course in enabled:
            error = course._policy_error(requirements.get(course))
            if error:
                raise ValidationError(error)

    @api.model_create_multi
    def create(self, vals_list):
        courses = super().create(vals_list)
        configured = courses.sudo().filtered(lambda c: c.gt_enabled or c.gt_company_id or c.gt_website_id)
        if configured:
            check_manager(self.env, configured.gt_company_id | configured.gt_website_id.company_id |
                          configured.website_id.company_id)
        return courses

    def write(self, vals):
        # Odoo 20 runs @api.constrains in sudo mode. Authorize both ends here.
        if any(key.startswith('gt_') for key in vals):
            issuer = self.env['res.company'].browse(vals.get('gt_company_id'))
            sites = self.env['website'].browse(vals.get('gt_website_id'))
            check_manager(self.env, issuer | sites.company_id)
        if any(key.startswith('gt_') for key in vals) or 'website_id' in vals:
            for course in self.sudo():
                if course.gt_company_id or any(key.startswith('gt_') for key in vals):
                    check_manager(self.env, course.gt_company_id | course.gt_website_id.company_id | course.website_id.company_id)
                if vals.get('gt_company_id', course.gt_company_id.id) != course.gt_company_id.id and (
                    course.gt_enabled or self.env['gt.course.credential'].sudo().search_count(
                        [('channel_id', '=', course.id)], limit=1)
                ):
                    raise ValidationError(_("Disable the policy first. Courses with credentials cannot change issuer."))
        result = super().write(vals)
        if 'website_id' in vals:
            self.sudo().filtered('gt_enabled')._check_policy()
        return result
