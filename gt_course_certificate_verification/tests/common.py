from odoo import Command
from odoo.tests import TransactionCase, new_test_user

from ..models.policy import MANAGER, OFFICER


class CertificateCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.a = cls.env.company
        cls.b = cls.env['res.company'].create({'name': 'Academy B'})
        cls.manager = cls.user('manager', MANAGER, cls.a)
        cls.officer = cls.user('officer', OFFICER + ',base.group_allow_export', cls.a)
        cls.other = cls.user('officer_b', OFFICER, cls.b)
        cls.both = cls.user('dual', OFFICER, cls.a | cls.b)
        cls.internal = cls.user('internal', 'base.group_user', cls.a)
        cls.portal = cls.user('student', 'base.group_portal', cls.a)
        cls.public = cls.env.ref('base.public_user')
        cls.site = cls.website(cls.a, 'a')
        cls.site_b = cls.website(cls.b, 'b')
        cls.course, cls.member = cls.enroll(cls.site, cls.portal)
        cls.Credential = cls.env['gt.course.credential']
        cls.Certificate = cls.env['gt.course.certificate']

    @classmethod
    def user(cls, login, groups, companies):
        return new_test_user(cls.env, login='gt176_' + login, groups=groups, company_id=companies[0].id,
                             context={'no_reset_password': True},
                             company_ids=[Command.set(companies.ids)])

    @classmethod
    def website(cls, company, label):
        return cls.env['website'].create(dict(name='School ' + label, company_id=company.id,
                                              gt_origin=f'https://{label}.example.org'))

    @classmethod
    def policy(cls, site):
        return dict(gt_enabled=True, gt_company_id=site.company_id.id, gt_website_id=site.id,
                    gt_title='Course Certificate', gt_mode='manual', gt_qualification='completion',
                    gt_validity='lifetime')

    @classmethod
    def enroll(cls, site, user, complete=True):
        course = cls.env['slide.channel'].create(dict(
            name='First course', website_id=site.id, is_published=True, enroll='public',
            user_id=cls.manager.id, **cls.policy(site)))
        lesson = cls.env['slide.slide'].create(dict(channel_id=course.id, name='Introduction',
                                                    slide_category='article', is_published=True))
        member = course._action_add_members(user.partner_id)
        if complete:
            lesson.with_user(user)._action_mark_completed()
        return course, member

    def assessment(self, course):
        survey = self.env['survey.survey'].create(dict(
            title='Final exam', scoring_type='scoring_with_answers', certification=True,
            certification_mail_template_id=False, is_attempts_limited=False,
            question_and_page_ids=[Command.create(dict(
                title='Two plus two?', question_type='simple_choice',
                suggested_answer_ids=[
                    Command.create(dict(value='Four', is_correct=True, answer_score=1)),
                    Command.create(dict(value='Five', is_correct=False, answer_score=0)),
                ]))]))
        slide = self.env['slide.slide'].create(dict(name='Exam', channel_id=course.id,
                                                   slide_category='certification', survey_id=survey.id,
                                                   is_published=True))
        course.write(dict(gt_qualification='assessment'))
        return slide

    def attempt(self, slide, correct):
        partner = self.portal.partner_id
        link = self.env['slide.slide.partner'].create(dict(
            slide_id=slide.id, partner_id=partner.id, channel_id=slide.channel_id.id))
        answer = slide.survey_id._create_answer(partner=partner, slide_id=slide.id, slide_partner_id=link.id)
        question = slide.survey_id.question_ids[0]
        choice = question.suggested_answer_ids.filtered(lambda a: a.is_correct == correct)
        answer._save_lines(question, choice.id)
        answer._mark_done()
        self.assertEqual(answer.scoring_success, correct)
        return answer

    def result(self, member=None):
        member = self.member if member is None else member
        return member.with_user(self.officer)._certificate_eligibility()[member.id]

    def identity(self, member=None):
        member = member or self.member
        return dict(company_id=member.channel_id.gt_company_id.id, partner_id=member.partner_id.id,
                    channel_id=member.channel_id.id, enrollment_id=member.id)

    def draft(self, user=None, member=None):
        user = user or self.officer
        credential = self.Credential.with_user(user).create(self.identity(member))
        return self.Certificate.with_user(user).create(dict(credential_id=credential.id))
