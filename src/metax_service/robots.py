from django.http import HttpResponse

rules = """
User-agent: *
Disallow: /admin/
Disallow: /v3/download/
""".strip()


def robots_txt(request):
    return HttpResponse(rules, content_type="text/plain")
