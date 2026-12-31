"""Permissions, on the notes of `manage.py seed_notes`. Run them in a project that has `iam`."""

from typing import Any
from unittest import mock

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import connection, models, transaction
from django.db.models import F, Prefetch
from django.db.models.fetch_modes import FETCH_RAISE, FieldFetchBlocked
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from angee.base.current_user import sudo, user_context
from angee.graphql.changes import mutation_tables
from angee.graphql.schemas import schemas
from angee.iam import writes, zed
from angee.iam.access import access_of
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

    def test_sharing_and_no_escalation(self) -> None:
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

        # Someone with `share` cannot grant a role whose permissions they lack, nor a role of another model.
        with user_context(self.admin):
            rule = ZedDefinition.objects.get(name="notes/note").as_zed()
            zed.save(
                rule.replace(
                    "relation editor: iam/user | iam/group#member",
                    "relation editor: iam/user | iam/group#member\n    relation owner: iam/user | iam/group#member",
                )
                .replace("permission delete = created_by", "permission delete = created_by + owner")
                .replace("permission share = delete", "permission share = delete + editor")
            )
            owner = Role.objects.get(name="notes/note#owner")
            system_admin = Role.objects.get(name="iam/system#admin")
        with user_context(self.bob):
            for bad_role in (owner, system_admin):
                with self.assertRaises(PermissionDenied):
                    self.plan.grants.create(role=bad_role, user=self.bob)
            self.plan.grants.create(role=viewer, user=self.alice)

        # Bulk delegation checks all grants for a target model in one batched query, not one per record.
        with user_context(self.alice):
            notes = list(Note.objects.filter(folder__name="Private")[:4])
            # Warm access cache before counting queries for the bulk grant itself.
            access_of(self.alice).condition(Grant, "add")
            with CaptureQueriesContext(connection) as queries:
                Grant.objects.bulk_create([Grant(role=viewer, user=self.bob, record=note) for note in notes])
            note_checks = [q for q in queries if "notes_note" in q["sql"] and "iam_grant" not in q["sql"]]
            self.assertEqual(len(note_checks), 1)

    @mock.patch("angee.iam.models.grant.MANY", 0)  # As if Bob had many.
    def test_a_grant_cannot_allow_itself(self) -> None:
        editor = Role.unscoped.get(name="notes/note#editor")
        with user_context(self.admin):
            rule = ZedDefinition.objects.get(name="notes/note").as_zed()
            zed.save(rule.replace("permission share = delete", "permission share = editor"))
            helper = Role.objects.create(name="note_helper")
            helper.implies.add(editor)
            self.plan.grants.create(role=helper, user=self.bob)
        with user_context(self.bob):
            snapshot = access_of(self.bob).before_writing(Grant)
            # Implied roles are not expanded a second time by `before_writing`.
            self.assertEqual(len(snapshot.roles[self.plan.grants.get(role=helper).content_type_id, editor.name]), 2)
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
            self.assertFalse(self.bob.has_module_perms("nonexistent"))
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

    def test_a_role_cannot_imply_itself(self) -> None:
        with user_context(self.admin):
            helper = Role.objects.create(name="helper")
            Role.objects.get(name="iam/system#viewer").implies.add(helper)
            with self.assertRaisesMessage(ValidationError, "depends on itself"):
                helper.implies.add(Role.objects.get(name="iam/system#editor"))  # By its rule, an editor is a viewer.

    def test_refused_changes_leave_everything_as_it_was(self) -> None:
        with user_context(self.bob):
            note = Note.objects.get(pk=self.shared.pk)
            original_version = note.version
            note.title = "Mine"
            shared = Note.objects.filter(pk=note.pk)
            new = Note(title="Mine", folder=note.folder)
            for write in (note.save, note.delete, new.save, lambda: shared.update(title="Mine"), shared.delete):
                with self.assertRaises(PermissionDenied):
                    write()
            self.assertEqual(note.version, original_version)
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

        # Deterministic creation semantics for `change_<field>`: no fresh model instantiation or extra default calls.
        with user_context(self.admin):
            rule = ZedDefinition.objects.get(name="notes/note").as_zed()
            zed.save(
                rule.replace(
                    "permission view =",
                    "permission change_created_at = nil\n"
                    "    permission change_created_by = nil\n"
                    "    permission change_body = nil\n"
                    "    permission view =",
                )
            )
        with user_context(self.alice):
            field = Note._meta.get_field("created_at")
            calls = 0
            real_now = timezone.now

            def counted_now() -> Any:
                nonlocal calls
                calls += 1
                return real_now()

            with (
                mock.patch.object(field, "default", counted_now),
                mock.patch.object(field, "_get_default", counted_now),
            ):
                created = Note.objects.create(title="Fresh", folder=self.plan.folder)
            self.assertEqual(created.title, "Fresh")
            self.assertEqual(calls, 1)  # Ran once for the record itself, never again during permission checking.
            with self.assertRaises(PermissionDenied):
                Note.objects.create(title="Forged", folder=self.plan.folder, created_by=self.bob)
            with self.assertRaises(PermissionDenied):
                Note.objects.create(title="Injected", folder=self.plan.folder, body="not default")
            # Implicit defaults follow Django's `field.get_default()`, including `None` for a nullable CharField.
            with mock.patch.object(Note._meta, "get_field", return_value=models.CharField(null=True)):
                self.assertTrue(writes.is_default_on_create(Note, "body", None))
                self.assertFalse(writes.is_default_on_create(Note, "body", ""))

    def test_not_equal_caveat_excludes_null(self) -> None:
        with user_context(self.admin):
            zed.save(
                'caveat notes/other_name(name string) { name != "Private" }\n'
                "definition notes/folder {\n"
                "    relation created_by: iam/user\n"
                "    relation parent: notes/folder\n"
                "    relation other: iam/user:* with notes/other_name\n"
                "    permission view = created_by + other\n"
                "    permission add = created_by\n"
                "    permission change = created_by\n"
                "    permission delete = created_by\n"
                "    permission share = delete\n"
                "}\n"
            )
        with user_context(self.bob):
            self.assertNotIn(self.plan.folder_id, set(Folder.objects.values_list("pk", flat=True)))
            self.assertIn(Folder.objects.get(name="Ideas").pk, set(Folder.objects.values_list("pk", flat=True)))
            caveat_q = zed.parse('caveat notes/c(title string) { title != "x" }').caveats["notes/c"].q
            self.assertIn("title__isnull", str(caveat_q))

    def test_mixed_operators_require_brackets(self) -> None:
        with self.assertRaises(ValidationError):
            zed.parse("definition notes/note { permission view = a & b + c }")
        with self.assertRaises(ValidationError):
            zed.parse("definition notes/note { permission view = a + b & c }")

    def test_a_link_to_a_hidden_record_keeps_the_row(self) -> None:
        with user_context(self.bob):  # He can't see the folder.
            note = Note.objects.select_related("folder").get(folder=self.plan.folder_id, pk=self.plan.pk)
            self.assertIsNone(note.folder)
            prefetched = Note.objects.prefetch_related(Prefetch("folder", Folder.objects.all())).get(pk=self.plan.pk)
            self.assertIsNone(prefetched.folder)
            self.assertFalse(Note.objects.filter(folder__name="Private").exists())
            strict = Note.objects.fetch_mode(FETCH_RAISE).get(pk=self.plan.pk)
            with self.assertRaises(FieldFetchBlocked):
                _ = strict.folder
            # GraphQL queries, filters and mutations all keep the hidden link as null.
            query_result = schemas["console"].execute_sync(
                "query($id: String!) { notes_notes_by_pk(id: $id) { title folder { name } } }",
                variable_values={"id": self.plan.sqid},
            )
            self.assertIsNone(query_result.errors)
            self.assertEqual(query_result.data, {"notes_notes_by_pk": {"title": "Plan", "folder": None}})
            filter_result = schemas["console"].execute_sync(
                "query($folder: String!) { "
                "notes_notes(where: {folder: {id: {_eq: $folder}}}) { title folder { name } } }",
                variable_values={"folder": self.plan.folder.sqid},
            )
            self.assertIsNone(filter_result.errors)
            self.assertEqual(filter_result.data, {"notes_notes": []})
            mutation_result = schemas["console"].execute_sync(
                "mutation($id: String!, $v: Int!) { update_notes_notes_by_pk("
                'pk_columns: {id: $id}, _set: {title: "Plan 2", version: $v}) { title folder { name } } }',
                variable_values={"id": self.plan.sqid, "v": self.plan.version},
            )
            self.assertIsNone(mutation_result.errors)
            self.assertEqual(mutation_result.data, {"update_notes_notes_by_pk": {"title": "Plan 2", "folder": None}})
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
