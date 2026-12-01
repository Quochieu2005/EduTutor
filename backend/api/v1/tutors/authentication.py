"""JWT authentication backed directly by the MongoDB tutors collection."""

from dataclasses import dataclass

from drf_spectacular.extensions import OpenApiAuthenticationExtension
from rest_framework import authentication, exceptions

from api.v1.accounts.authentication import (
    active_tutor_for_payload, decode_access_token, require_password_change_done,
)
from tutors.documents import Tutor


@dataclass
class TutorPrincipal:
    tutor: Tutor

    @property
    def is_authenticated(self):
        return True

    @property
    def id(self):
        return int(self.tutor.id)

    @property
    def pk(self):
        return self.id


class TutorJWTAuthentication(authentication.BaseAuthentication):
    keyword = 'Bearer'

    def authenticate(self, request):
        payload = decode_access_token(request)
        if payload is None:
            return None
        if payload.get('actor') != 'tutor':
            raise exceptions.AuthenticationFailed('Access token gia sư không hợp lệ.')
        tutor = active_tutor_for_payload(payload)
        require_password_change_done(request, tutor)
        return TutorPrincipal(tutor), payload

    def authenticate_header(self, request):
        return self.keyword


class TutorJWTAuthenticationScheme(OpenApiAuthenticationExtension):
    target_class = 'api.v1.tutors.authentication.TutorJWTAuthentication'
    name = 'TutorBearerAuth'

    def get_security_definition(self, auto_schema):
        return {
            'type': 'http',
            'scheme': 'bearer',
            'bearerFormat': 'JWT',
            'description': 'Access token trả về từ API đăng nhập gia sư.',
        }
