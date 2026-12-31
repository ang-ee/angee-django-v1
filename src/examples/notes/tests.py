"""Permissions, on the notes of `manage.py seed_notes`. Run them in a project that has `iam`."""

from typing import Any
from unittest import mock

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import transaction
from django.db.models import F, OuterRef, Subquery
from django.test import TestCase

from angee.base.current_user import sudo, user_context
from angee.graphql.changes import mutation_tables
from angee.graphql.schemas import schemas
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

    @mock.patch("angee.iam.models.grant.MANY", 0)  # As if Bob had many.
    def test_a_grant_cannot_allow_itself(self) -> None:
        editor = Role.unscoped.get(name="notes/note#editor")
        with user_context(self.admin):
            rule = ZedDefinition.objects.get(name="notes/note").as_zed()
            zed.save(rule.replace("permission share = delete", "permission share = editor"))
        with user_context(self.bob):
            Grant.objects.create(role=editor, user=self.alice, record=self.plan)
            grants = [Grant(role=editor, user=self.bob, record=self.private)]
            for write in (grants[0].save, lambda: Grant.objects.bulk_create(grants)):
                with self.assertRaises(PermissionDenied):
                    write()

    def test_a_role_on_the_system_through_one_that_implies_it(self) -> None:
        with user_context(self.admin):
            helper = Role.objects.create(name="helper")
            helper.implies.add(Role.objects.get(name="iam/system#viewer"))
            Grant.objects.create(role=helper, user=self.bob)
        with user_context(self.bob):
            self.assertIn(self.private, Note.objects.all())
            self.assertTrue(self.bob.has_module_perms("notes"))
            self.assertIn("notes.view_note", self.bob.get_all_permissions())
            with self.assertRaises(PermissionDenied):
                self.private.save()

    def test_access_follows_the_transaction(self) -> None:
        with user_context(self.admin):
            self.assertTrue(self.admin.is_superuser)
            with transaction.atomic():
                User.objects.filter(pk=self.admin.pk).update(is_active=False)
                self.assertFalse(self.admin.is_superuser)
                self.assertFalse(Note.objects.exists())
                transaction.set_rollback(True)
            self.assertTrue(self.admin.is_superuser)

    def test_role_implications_cannot_loop_through_rules_and_database(self) -> None:
        with user_context(self.admin):
            editor = Role.objects.get(name="iam/system#editor")
            viewer = Role.objects.get(name="iam/system#viewer")
            helper = Role.objects.create(name="helper")
            viewer.implies.add(helper)
            for related, role in ((helper.implies, editor), (editor.implied_by, helper)):
                with self.assertRaisesMessage(ValidationError, "would imply itself"), transaction.atomic():
                    related.add(role)

            system = ZedDefinition.objects.get(name="iam/system").as_zed()
            zed.save(system.replace(" | iam/system#editor", ""))
            helper.implies.add(editor)
            with self.assertRaisesMessage(ValidationError, "would imply itself"):
                zed.save(system)
            grant = Grant(role=helper, user=self.bob, record=self.private)
            grant.clean()
            grant.save()
        with user_context(self.bob):
            self.assertTrue(self.bob.has_perm("notes.change_note", self.private))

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

    def test_reusing_a_queryset_after_writing(self) -> None:
        with user_context(self.alice):
            notes = Note.objects.filter(pk=self.plan.pk)
            self.assertEqual(list(notes), [self.plan])
            notes.update(title="Updated")
            self.assertEqual(list(notes)[0].title, "Updated")
            notes.delete()
            self.assertEqual(list(notes), [])

    def test_methods_and_fields(self) -> None:
        with user_context(self.bob):  # An editor of this note, but not of its folder.
            Note.objects.filter(pk=self.plan.pk).update(title="A better plan")
            for write in (self.plan.publish, lambda: Note.objects.filter(pk=self.plan.pk).update(folder=None)):
                with self.assertRaises(PermissionDenied):
                    write()

    def test_a_hidden_field_in_a_subquery_and_an_update(self) -> None:
        with user_context(self.admin):
            rule = ZedDefinition.objects.get(name="notes/note").as_zed()
            zed.save(rule.replace("permission view =", "permission view_body = delete\n    permission view ="))
        with user_context(self.bob):
            notes = Note.objects.filter(pk=self.plan.pk, body__isnull=True)
            # The inner query is unscoped. Its reference to the outer note still belongs to Bob's query.
            copy = Note.unscoped.filter(pk=OuterRef("pk")).annotate(text=OuterRef("body")).values("text")
            note = notes.annotate(copied=Subquery(copy)).get()
            self.assertIsNone(note.body)
            self.assertIsNone(note.copied)
            self.assertEqual(notes.update(title="Updated"), 1)
            self.assertEqual(notes.get().title, "Updated")
            self.assertIn(note, Note.objects.exclude(body="Anything"))
            for values in ({"title": F("body")}, {"body": "A guess"}):
                with self.assertRaises(PermissionDenied):
                    notes.update(**values)
            note.title = F("body")
            with self.assertRaises(PermissionDenied):
                note.save(update_fields=["title"])

    def test_a_link_to_a_hidden_record_keeps_the_row(self) -> None:
        with user_context(self.bob):  # He can't see the folder.
            note = Note.objects.select_related("folder").get(folder=self.plan.folder_id, pk=self.plan.pk)
            self.assertIsNone(note.folder)
        with user_context(self.admin):
            self.assertEqual(Note.objects.filter(pk=self.plan.pk, folder__name="Private").update(title="Updated"), 1)

    def test_a_transaction_reports_once(self) -> None:
        with mock.patch("angee.graphql.changes.get_channel_layer") as layer, user_context(self.alice):
            layer().group_send = send = mock.AsyncMock()
            with self.captureOnCommitCallbacks(execute=True):
                for title in ("One", "Two"):
                    Folder.objects.create(name=title)
        send.assert_awaited_once()

    def test_a_preview_reports_no_changes_in_the_surrounding_transaction(self) -> None:
        reported: set[str] = set()
        with user_context(self.alice), mutation_tables.set(reported), self.captureOnCommitCallbacks(execute=True):
            folder = Folder.objects.create(name="Inbox")
            result = schemas["console"].execute_sync(
                'mutation($folder:ID) @preview {insert_notes_notes_one(object:{title:"Try", folder:$folder}){title}}',
                variable_values={"folder": folder.sqid},
            )
            self.assertIsNone(result.errors)
            self.assertFalse(Note.objects.filter(title="Try").exists())
        self.assertIn(Folder._meta.db_table, reported)
        self.assertNotIn(Note._meta.db_table, reported)

    def test_a_union_ordered_by_a_selected_field(self) -> None:
        with user_context(self.bob):
            ids = Note.objects.order_by().values_list("pk", flat=True)
            both = ids.filter(pk=self.plan.pk).union(ids.exclude(pk=self.plan.pk))
            self.assertEqual(list(both.order_by(F("id"))), sorted(ids))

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
