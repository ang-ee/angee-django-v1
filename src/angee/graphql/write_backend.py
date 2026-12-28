from strawberry_django.mutations import resolvers


class ModelWriteBackend:
    """Validate and save rows for `hasura_resource`. Rows are named by their sqid."""

    def __init__(self, model):
        self.model = model

    def create(self, info, data):
        return resolvers.create(info, self.model, data, key_attr="sqid")

    def update(self, info, sqid, data):
        return resolvers.update(info, self.model.objects.get(sqid=sqid), data, key_attr="sqid")

    def delete(self, info, sqid):
        return resolvers.delete(info, self.model.objects.get(sqid=sqid))
