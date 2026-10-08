"""Serialization helper shared by every mixin that resolves refdata model instances."""


class RefdataMixin:
    def _serialize_refdata(self, obj) -> dict:
        serializer_cls = obj.get_serializer_class()
        serializer_cls.omit_related = True
        return dict(serializer_cls(obj).data)
