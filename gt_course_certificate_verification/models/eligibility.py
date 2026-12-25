from odoo import _, api, models
from odoo.exceptions import AccessError, ValidationError

from .policy import OFFICER


class Enrollment(models.Model):
    _inherit = 'slide.channel.partner'

    def write(self, vals):
        if {'partner_id', 'channel_id'} & vals.keys():
            changed = self.filtered(lambda e: vals.get('partner_id', e.partner_id.id) != e.partner_id.id
                                    or vals.get('channel_id', e.channel_id.id) != e.channel_id.id)
            if changed and self.env['gt.course.credential'].sudo().search_count(
                [('enrollment_id', 'in', changed.ids)], limit=1
            ):
                raise ValidationError(_("An enrollment linked to a credential cannot be reassigned."))
        return super().write(vals)

    def _certificate_eligibility(self):
        """Return qualification and first-issue candidacy separately, keyed by enrollment."""
        if not self.env.su and not self.env.user.has_group(OFFICER):
            raise AccessError(_("Certificate officer access required."))
        members = self.exists()
        members.check_access('read')
        members.channel_id.check_access('read')
        companies = self.env.companies
        # Read restricted policy fields only for checked memberships. Limit exam
        # evidence to those issuers, courses and learners before elevating.
        allowed = members.sudo().filtered(lambda e: e.channel_id.gt_company_id in companies and
                                          e.channel_id.gt_enabled and
                                          (not e.partner_id.company_id or e.partner_id.company_id == e.channel_id.gt_company_id))
        exams = allowed.channel_id.filtered(lambda c: c.gt_qualification == 'assessment')._required_certifications()
        slides = [s.id for group in exams.values() for s in group]
        evidence = {}
        if slides:
            attempts = self.env['survey.user_input'].sudo().search([
                ('partner_id', 'in', allowed.partner_id.ids), ('slide_id', 'in', slides),
                ('state', '=', 'done'), ('test_entry', '=', False), ('scoring_success', '=', True),
            ], order='id')
            for attempt in attempts:
                link = attempt.slide_partner_id
                if (link.slide_id == attempt.slide_id and link.partner_id == attempt.partner_id
                        and attempt.survey_id == link.slide_id.survey_id):
                    evidence[(link.partner_id.id, link.slide_id.id)] = attempt.id
        versions = self.env['gt.course.certificate'].search([
            ('enrollment_id', 'in', allowed.ids), ('state', '!=', 'draft'),
        ])
        issued = set(versions.enrollment_id.ids)
        results = {}
        for member in members.sudo():
            course = member.channel_id
            required = exams.get(course, ())
            passed = {s.id: evidence.get((member.partner_id.id, s.id)) for s in required}
            error = False
            if not member.active:
                code, reason = 'ARCHIVED_ENROLLMENT', _("Enrollment is archived.")
            elif not member.partner_id.active or not course.active or member.member_status == 'invited':
                code, reason = 'INVALID_ENROLLMENT', _("An active course and enrolled learner are required.")
            elif not course.gt_enabled:
                code, reason = 'FEATURE_DISABLED', _("Certificates are disabled.")
            elif member not in allowed:
                code, reason = 'COMPANY_MISMATCH', _("Issuer or learner is outside the permitted company.")
            elif error := course._policy_error(required):
                code, reason = 'INVALID_CONFIGURATION', error
            elif course.gt_qualification == 'assessment' and not all(passed.values()):
                code, reason = 'ASSESSMENT_NOT_PASSED', _("Pass every required certification.")
            elif member.member_status != 'completed':
                code, reason = 'COURSE_INCOMPLETE', _("Course is incomplete.")
            elif not member.completion_date:
                code, reason = 'COMPLETION_DATE_MISSING', _("Completion date is missing.")
            elif member.id in issued:
                code, reason = 'ALREADY_ISSUED', _("This credential has already been issued.")
            else:
                code, reason = 'ELIGIBLE', _("Eligible for a first certificate.")
            results[member.id] = dict(
                eligible=code in ('ELIGIBLE', 'ALREADY_ISSUED'), can_issue=code == 'ELIGIBLE',
                reason_code=code, reason=reason, enrollment_id=member.id,
                completion_date=member.completion_date, assessment_evidence=passed if member in allowed else {},
                company_id=course.gt_company_id.id if member in allowed else False,
                qualification_type=course.gt_qualification if member in allowed else False,
            )
        for missing in self - members:
            results[missing.id] = dict(eligible=False, can_issue=False, reason_code='INVALID_ENROLLMENT',
                                       reason=_("Enrollment no longer exists."), enrollment_id=missing.id,
                                       completion_date=False, assessment_evidence={}, company_id=False,
                                       qualification_type=False)
        return results

    @api.model
    def action_eligible_students(self):
        if not self.env.user.has_group(OFFICER):
            raise AccessError(_("Certificate officer access required."))
        members = self.search([('active', '=', True), ('member_status', '=', 'completed'),
                               ('completion_date', '!=', False)])
        results = members._certificate_eligibility()
        return {
            'type': 'ir.actions.act_window', 'name': _("Eligible Students"),
            'res_model': self._name,
            'views': [(self.env.ref('gt_course_certificate_verification.eligible_list').id, 'list')],
            'domain': [('id', 'in', [key for key, result in results.items() if result['can_issue']])],
        }
