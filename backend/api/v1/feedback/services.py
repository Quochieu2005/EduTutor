from accounts.documents import Student
from core.documents import Complaint, Payment
from lessons.documents import LearningRequest, Lesson, Review, TutorQuestion
from tutors.documents import Tutor


def review_payload(review):
    return {
        'id': int(review.id), 'lesson_id': int(review.lesson.id),
        'student': review.student.name, 'tutor': review.tutor.name,
        'rating': review.rating, 'comment': review.comment,
        'admin_reply': review.admin_reply,
        'created_at': getattr(review, 'created_at', None),
    }


def question_payload(question):
    return {
        'id': int(question.id), 'tutor': question.tutor.name,
        'student': question.student.name, 'content': question.content,
        'answer': question.answer,
        'created_at': question.created_at, 'answered_at': question.answered_at,
    }


def complaint_payload(complaint):
    return {
        'id': int(complaint.id), 'sender_type': complaint.sender_type,
        'target_type': complaint.target_type, 'target_id': complaint.target_id,
        'target_label': complaint.target_label, 'content': complaint.content,
        'status': complaint.status, 'response_message': complaint.response_message,
        'response_sent_at': complaint.response_sent_at, 'created_at': complaint.created_at,
    }


def complaint_target_allowed(actor_type, actor, values):
    """A complaint may only point at records the sender is part of."""
    target_type, target_id = values['target_type'], values.get('target_id')
    if target_id is None or target_type == 'other':
        return True
    mine = {actor_type: actor}
    if target_type == 'lesson':
        return Lesson.objects(id=target_id, **mine).first() is not None
    if target_type == 'payment':
        return Payment.objects(id=target_id, **mine).first() is not None
    if target_type == 'tutor' and actor_type == 'student':
        return Tutor.objects(id=target_id).first() is not None
    if target_type == 'student' and actor_type == 'tutor':
        student = Student.objects(id=target_id).first()
        return student is not None and (
            LearningRequest.objects(tutor=actor, student=student).first() is not None
            or Lesson.objects(tutor=actor, student=student).first() is not None
        )
    return False


def create_complaint(*, actor_type, actor, values):
    return Complaint(
        sender_type=actor_type, sender_id=int(actor.id), sender_name=actor.name,
        sender_email=actor.email, status='new', **values,
    ).save()
