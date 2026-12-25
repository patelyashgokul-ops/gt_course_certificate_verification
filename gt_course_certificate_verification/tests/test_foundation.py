from datetime import date, datetime, timezone

from psycopg2.errors import RestrictViolation, UniqueViolation

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import new_test_user, tagged
from odoo.tools import mute_logger

from ..models.certificate import effective_status
from .common import CertificateCase


@tagged('post_install', '-at_install')
class TestFoundation(CertificateCase):
    def test_01_install(self):
        self.assertEqual(self.env.ref('base.module_gt_course_certificate_verification').state, 'installed')
        self.assertTrue(self.env.ref('gt_course_certificate_verification.register_menu').action)

    def test_02_default(self):
        course = self.env['slide.channel'].create({'name': 'Ordinary'})
        self.assertFalse(course.gt_enabled)

    def test_03_manager(self):
        self.course.with_user(self.manager).write(dict(gt_mode='auto', gt_validity='fixed', gt_months=12))
        self.assertEqual(self.course.gt_months, 12)
        settings = self.env['gt.certificate.settings'].with_user(self.manager).create(dict(
            website_id=self.site.id, origin='https://academy.example.org', issuer_name='School'))
        settings.action_save()
        self.assertEqual(self.a.gt_issuer_name, 'School')
        self.assertEqual(self.site.gt_privacy, 'masked')
        self.assertEqual(self.site.gt_origin, 'https://academy.example.org')

    def test_04_officer(self):
        with self.assertRaises(AccessError):
            self.course.with_user(self.officer).write({'gt_enabled': False})
        with self.assertRaises(AccessError):
            self.site.with_user(self.officer).write({'gt_privacy': 'authorized'})

    def test_05_duration(self):
        with self.assertRaises(ValidationError):
            self.course.write(dict(gt_validity='fixed', gt_months=0))
        with self.assertRaises(ValidationError):
            self.course.write(dict(gt_mode='auto', gt_qualification='assessment'))

    def test_06_company(self):
        self.course.gt_enabled = False
        with self.assertRaises(AccessError):
            self.course.with_user(self.manager).write(dict(gt_company_id=self.b.id))
        with self.assertRaises(ValidationError):
            self.course.write(dict(gt_enabled=True, gt_company_id=False))

    def test_07_site(self):
        with self.assertRaises(ValidationError):
            self.course.gt_website_id = self.site_b
        with self.assertRaises(ValidationError):
            self.site.company_id = self.b

    def test_08_origin(self):
        for url in ('http://school.org', 'https://a.org/path', 'https://u@a.org', 'https://a.org?x',
                    'http://localhost.evil', 'https://a.org:99999', False):
            with self.assertRaises(ValidationError):
                self.site.gt_origin = url
        self.site.gt_origin = 'http://localhost:8069'

    def test_09_completed(self):
        result = self.result()
        self.assertTrue(result['can_issue'])
        self.assertTrue(result['completion_date'])
        action = self.member.with_user(self.officer).action_eligible_students()
        self.assertIn(self.member.id, action['domain'][0][2])

    def test_10_incomplete(self):
        _, member = self.enroll(self.site, self.portal, False)
        self.assertEqual(self.result(member)['reason_code'], 'COURSE_INCOMPLETE')

    def test_11_failed(self):
        self.attempt(self.assessment(self.course), False)
        self.assertEqual(self.result()['reason_code'], 'ASSESSMENT_NOT_PASSED')

    def test_12_passed(self):
        exam = self.assessment(self.course)
        attempt = self.attempt(exam, True)
        self.assertEqual(self.result()['assessment_evidence'], {exam.id: attempt.id})
        self.assertTrue(self.result()['eligible'])
        self.assessment(self.course)
        self.assertFalse(self.result()['eligible'])

    def test_13_unrelated(self):
        course, _member = self.enroll(self.site, self.portal)
        self.attempt(self.assessment(course), True)
        self.assessment(self.course)
        self.assertFalse(self.result()['eligible'])

    def test_14_completion_only(self):
        self.assertEqual(self.result()['qualification_type'], 'completion')
        self.assertEqual(self.result()['assessment_evidence'], {})
        self.assertTrue(self.result()['eligible'])

    def test_15_disabled(self):
        self.course.gt_enabled = False
        with self.assertRaises(AccessError):
            self.result()
        self.assertEqual(self.member.with_user(self.manager)._certificate_eligibility()[self.member.id]['reason_code'],
                         'FEATURE_DISABLED')

    def test_16_archived(self):
        self.member.action_archive()
        self.assertEqual(self.result()['reason_code'], 'ARCHIVED_ENROLLMENT')
        self.assertFalse(self.result(self.member.browse(2147483646))['eligible'])

    def test_17_missing_date(self):
        self.member.completion_date = False
        self.assertEqual(self.result()['reason_code'], 'COMPLETION_DATE_MISSING')

    @mute_logger('odoo.sql_db')
    def test_18_duplicate(self):
        self.draft()
        with self.assertRaises(UniqueViolation):
            self.Credential.with_user(self.officer).create(self.identity())

    def test_19_mismatch(self):
        for field, value in [('channel_id', self.course.id + 1), ('partner_id', self.internal.partner_id.id)]:
            with self.assertRaises(ValidationError):
                self.Credential.with_user(self.officer).create(dict(self.identity(), **{field: value}))

    @mute_logger('odoo.sql_db')
    def test_20_revision(self):
        draft = self.draft()
        with self.assertRaises(UniqueViolation):
            draft.create(dict(credential_id=draft.credential_id.id))

    def test_21_forge(self):
        for values in [dict(state='issued'), dict(issue_datetime='2026-01-01'), dict(verification_token_digest='x'),
                       dict(assessment_evidence_reference='x'), dict(state='superseded'), dict(state='revoked')]:
            with self.assertRaises(AccessError):
                self.Certificate.with_user(self.officer).create(values)

    def test_22_write(self):
        draft = self.draft()
        for field in ('state', 'verification_token_digest', 'recipient_name_snapshot', 'revocation_reason'):
            with self.assertRaises(AccessError):
                draft.with_user(self.manager).write({field: 'revoked'})
        with self.assertRaises(AccessError):
            draft.copy()
        with self.assertRaises(AccessError):
            draft.unlink()

    def test_23_replacement(self):
        draft = self.draft()
        with self.assertRaises(AccessError):
            draft.write(dict(replacement_id=draft.id))
        with self.assertRaises(AccessError):
            draft.create(dict(credential_id=draft.credential_id.id, supersedes_id=draft.id))

    def test_24_identity(self):
        draft = self.draft()
        with self.assertRaises(AccessError):
            draft.credential_id.write(dict(partner_id=self.internal.partner_id.id))
        with self.assertRaises(ValidationError):
            self.member.partner_id = self.internal.partner_id
        self.course.gt_enabled = False
        with self.assertRaises(ValidationError):
            self.course.gt_company_id = self.b

    @mute_logger('odoo.sql_db')
    def test_25_source(self):
        draft = self.draft()
        with self.assertRaises(RestrictViolation):
            self.member.unlink()
        self.member.action_archive()
        self.assertTrue(draft.exists())
        self.assertEqual(draft.credential_id.certificate_count, 1)

    def test_26_companies(self):
        first = self.draft()
        _, member = self.enroll(self.site_b, self.other)
        second = self.draft(self.other, member)
        for user, expected in [(self.officer, first), (self.other, second), (self.both, first | second)]:
            records = self.Certificate.with_user(user).with_context(allowed_company_ids=user.company_ids.ids)
            self.assertEqual(records.search([]), expected)
        with self.assertRaises(AccessError):
            second.with_user(self.officer).read(['name'])
        with self.assertRaises(AccessError):
            first.with_user(self.other).credential_id.read(['company_id'])

    def test_27_foreign_creation(self):
        with self.assertRaises((AccessError, ValidationError)):
            self.Credential.with_user(self.officer).create(dict(self.identity(), company_id=self.b.id))

    def test_28_cross_link(self):
        draft = self.draft()
        with self.assertRaises(AccessError):
            self.Certificate.with_user(self.other).create(dict(credential_id=draft.credential_id.id))
        with self.assertRaises(AccessError):
            draft.credential_id.with_user(self.other).write({'active_certificate_id': draft.id})

    def denied(self, user):
        for model in (self.Credential, self.Certificate):
            with self.assertRaises(AccessError):
                model.with_user(user).search([])
            with self.assertRaises(AccessError):
                model.with_user(user).create({})

    def test_29_internal(self):
        self.denied(self.internal)

    def test_30_portal(self):
        self.denied(self.portal)

    def test_31_public(self):
        self.denied(self.public)

    def test_32_context(self):
        model = self.Certificate.with_user(self.officer).with_context(
            allow_issue=True, default_state='issued', default_name='fake', default_issue_datetime='2025-01-01')
        credential = self.Credential.with_user(self.officer).create(self.identity())
        draft = model.create(dict(credential_id=credential.id))
        self.assertEqual(draft.state, 'draft')
        self.assertFalse(draft.name or draft.issue_datetime)
        with self.assertRaises(AccessError):
            draft.write(dict(state='issued'))

    def test_33_export(self):
        draft = self.draft()
        self.assertNotIn('verification_token_digest', draft.fields_get())
        with self.assertRaises(AccessError):
            draft.export_data(['verification_token_digest'])

    def test_34_configuration(self):
        with self.assertRaises(AccessError):
            self.site.with_user(self.internal).write(dict(gt_origin='https://evil.example.org'))
        settings = self.env['gt.certificate.settings'].with_user(self.manager)
        with self.assertRaises(AccessError):
            settings.create(dict(website_id=self.site_b.id, origin='https://evil.example.org')).action_save()
        with self.assertRaises(AccessError):
            self.course.with_user(self.officer).write(dict(gt_title='Unauthorized'))

    def test_35_expiry(self):
        now = datetime(2026, 1, 2, 2, tzinfo=timezone.utc)
        day = date(2026, 1, 1)
        self.assertEqual(effective_status('issued', day, 'America/New_York', now), 'valid')
        self.assertEqual(effective_status('issued', day, 'Asia/Kolkata', now), 'expired')
        self.assertEqual(effective_status('issued', False, 'UTC', now), 'valid')
        for state in ('revoked', 'draft', 'superseded'):
            self.assertEqual(effective_status(state, day, 'UTC', now), state)
        draft = self.draft()
        self.assertEqual(draft.effective_status, 'draft')
        self.assertFalse(draft.search([('effective_status', '=', 'expired')]))

    def test_native_course_author(self):
        author = new_test_user(self.env, login='gt_author', groups='website_slides.group_website_slides_manager',
                               context={'no_reset_password': True})
        course = self.course.with_user(author).create({'name': 'Unconfigured course'})
        course.write({'name': 'Renamed course'})
        self.assertFalse(course.sudo().gt_enabled)
        with self.assertRaises(AccessError):
            course.write(self.policy(self.site))
        with self.assertRaises(AccessError):
            course.with_context(default_gt_enabled=True).create({'name': 'Forged', **self.policy(self.site)})

    def test_private_material(self):
        draft = self.draft()
        attachment = self.env['ir.attachment'].create({
            'name': 'Private evidence', 'raw': b'Private', 'res_model': draft._name, 'res_id': draft.id,
        })
        message = self.env['mail.message'].create({
            'model': draft._name, 'res_id': draft.id, 'body': 'Audit entry', 'message_type': 'notification',
        })
        for user in (self.other, self.public, self.portal, self.internal):
            with self.assertRaises(AccessError):
                attachment.with_user(user).read(['raw'])
            with self.assertRaises(AccessError):
                message.with_user(user).read(['body'])
        with self.assertRaises(AccessError):
            attachment.with_user(self.officer).write({'public': True})
        with self.assertRaises(AccessError):
            message.with_user(self.officer).unlink()

    def test_shared_course(self):
        self.course.website_id = False
        self.assertTrue(self.result()['eligible'])
        with self.assertRaises(ValidationError):
            self.course.write({'gt_company_id': False})
        with self.assertRaises(AccessError):
            self.course.with_user(self.manager).create(dict(name='Foreign', **self.policy(self.site_b)))

    def test_invalidated_exam(self):
        exam = self.assessment(self.course)
        exam.is_published = False
        self.assertEqual(self.result()['reason_code'], 'INVALID_CONFIGURATION')

    def test_learner_company_change(self):
        learner = self.user('learner', 'base.group_portal', self.a)
        _, member = self.enroll(self.site, learner)
        self.draft(member=member)
        with self.assertRaises(ValidationError):
            learner.partner_id.write({'company_id': self.b.id})

    def test_officer_navigation(self):
        action = self.env.ref('gt_course_certificate_verification.eligible_action').with_user(self.officer).run()
        self.assertIn(self.member.id, action['domain'][0][2])
        with self.assertRaises(AccessError):
            self.env.ref('gt_course_certificate_verification.eligible_action').with_user(self.internal).run()
        draft = self.draft()
        for model in (draft, draft.credential_id):
            self.assertTrue(model.get_view(view_type='form')['arch'])

    def test_dual_active_company(self):
        first = self.draft()
        _, member = self.enroll(self.site_b, self.other)
        second = self.draft(self.other, member)
        for company, record in [(self.a, first), (self.b, second)]:
            scoped = self.Certificate.with_user(self.both).with_context(allowed_company_ids=company.ids)
            self.assertEqual(scoped.search([]), record)
            self.assertEqual(scoped.search([]).credential_id.certificate_count, 1)
        with self.assertRaises(AccessError):
            self.Certificate.with_user(self.officer).with_context(allowed_company_ids=self.b.ids).search([])
