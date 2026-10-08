from rest_framework import status
from rest_framework.response import Response
from drf_yasg.openapi import Schema
from drf_yasg.utils import swagger_auto_schema

from apps.common.views import CommonViewSet
from apps.retriever.services.datacite_conversion import DataciteToMetax


class DataciteConversionViewSet(CommonViewSet):

    @swagger_auto_schema(request_body=Schema(type="object"), responses={200: Schema(type="object")})
    def convert_from_datacite(self, request):
        converter = DataciteToMetax()
        metax_data = converter.convert(datacite=request.data)
        return Response(metax_data, status=status.HTTP_200_OK)

