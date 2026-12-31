"""Permissions, on the notes of `manage.py seed_notes`. Run them in a project that has `iam`."""

from typing import Any

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.test import TestCase

from angee.base.current_user import sudo, user_context
from angee.iam import zed
from angee.iam.models import Grant, Role, User, ZedDefinition
from examples.notes.models import Folder, Note


def may(user: User, permission: str, record: Any) -> bool:
    """`permissions.zed` in plain Python, one record at a time."""
    if record is None:
        return False
    grants = [grant for grant in record.grants.all() if grant.user == user or grant.group in user.groups.all()]
    roles = {grant.role.name.partition("#")[2] for grant in grants}
    parent = record.parent if isinstance(record, Folder) else record.folder
    if permission == "delete":
        return record.created_by == user or may(user, "delete", parent)
    role, more = {"change": ("editor", "delete"), "view": ("viewer", "change")}[permission]
    return role in roles or may(user, more, record) or may(user, permission, parent)


class PermissionTests(TestCase):
    @classmethod
    def setUpTestData(cls) -> None:
        call_command("seed_notes", count=30, verbosity=0)
        with sudo():
            cls.admin, cls.alice, cls.bob = User.objects.order_by("username")
            cls.plan = Note.objects.get(title="Plan")  # Alice's, and Bob is an editor.
            cls.private = Note.objects.filter(folder__name="Private").exclude(pk=cls.plan.pk)[0]
            cls.shared = Note.objects.filter(folder__name="Backend")[0]  # Bob may view it, by its top folder.

    def test_everyone_gets_what_the_rules_say(self) -> None:
        for user in (self.alice, self.bob):
            for model in (Folder, Note):
                with sudo():
                    records = list(model.objects.all())
                    expected = {
                        name: {r.pk for r in records if may(user, name, r)} for name in ("view", "change", "delete")
                    }
                with user_context(user):
                    self.assertEqual({record.pk for record in model.objects.all()}, expected["view"])
                for name, ids in expected.items():
                    perm = f"notes.{name}_{model._meta.model_name}"
                    self.assertEqual({record.pk for record in records if user.has_perm(perm, record)}, ids)

    def test_sharing(self) -> None:
        viewer = Role.unscoped.get(name="notes/note#viewer")
        with user_context(self.bob), self.assertRaises(PermissionDenied):
            Grant.objects.create(role=viewer, user=self.bob, record=self.private)
        with user_context(self.alice):
            grant = self.private.grants.create(role=viewer, user=self.bob)
        with user_context(self.bob):
            self.assertIn(self.private, Note.objects.all())
        with user_context(self.alice):
            grant.delete()
        with user_context(self.bob):
            self.assertNotIn(self.private, Note.objects.all())

    def test_a_role_on_the_system_through_one_that_implies_it(self) -> None:
        with user_context(self.admin):
            helper = Role.objects.create(name="helper")
            helper.implies.add(Role.objects.get(name="iam/system#viewer"))
            Grant.objects.create(role=helper, user=self.bob)
        with user_context(self.bob):
            self.assertIn(self.private, Note.objects.all())
            with self.assertRaises(PermissionDenied):
                self.private.save()

    def test_refused_changes_leave_everything_as_it_was(self) -> None:
        with user_context(self.bob):
            note = Note.objects.get(pk=self.shared.pk)
            note.title = "Mine"
            shared = Note.objects.filter(pk=note.pk)
            new = Note(title="Mine", folder=note.folder)
            for write in (note.save, note.delete, new.save, lambda: shared.update(title="Mine"), shared.delete):
                with self.assertRaises(PermissionDenied):
                    write()
            self.assertEqual(shared.get().title, self.shared.title)
            self.assertFalse(Note.objects.filter(title="Mine").exists())

    def test_methods_and_fields(self) -> None:
        with user_context(self.bob):  # An editor of this note, but not of its folder.
            Note.objects.filter(pk=self.plan.pk).update(title="A better plan")
            for write in (self.plan.publish, lambda: Note.objects.filter(pk=self.plan.pk).update(folder=None)):
                with self.assertRaises(PermissionDenied):
                    write()

    def test_editing_a_rule(self) -> None:
        with user_context(self.admin):
            rule = str(ZedDefinition.objects.get(name="notes/note").as_zed())
            with self.assertRaises(ValidationError):
                zed.save(rule.replace("folder->view", "folder->read"))
            zed.save(rule.replace(" + folder->view", ""))
        with user_context(self.bob):
            self.assertNotIn(self.shared, Note.objects.all())
            self.assertIn(self.plan, Note.objects.all())

    def test_a_damaged_rule_gives_no_access(self) -> None:
        with sudo():
            ZedDefinition.objects.filter(name="notes/note").update(content={"permissions": 5})
        for user, sees_any in ((self.admin, True), (self.alice, False)):
            with user_context(user):
                self.assertEqual(Note.objects.exists(), sees_any)
