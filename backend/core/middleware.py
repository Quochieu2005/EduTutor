from django.http import JsonResponse


class OversizedNumberMiddleware:
    """MongoDB integers are 64-bit: a longer number in a URL or form is bad input, not a crash."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        if not isinstance(exception, OverflowError):
            return None
        return JsonResponse(
            {'detail': 'Số nhập vào quá lớn.'}, status=400,
            json_dumps_params={'ensure_ascii': False},
        )
