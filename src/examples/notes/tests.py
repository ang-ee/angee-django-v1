"""Permissions, on the notes of `manage.py seed_notes`. Run them in a project that has `iam`."""

import asyncio
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from typing import Any
from unittest import mock

import strawberry
from django.apps import apps
from django.contrib.auth import models as auth
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import connection, models, transaction
from django.db.migrations.state import ProjectState
from django.db.models import F, Prefetch, Window
from django.db.models.expressions import DatabaseDefault
from django.db.models.fetch_modes import FETCH_RAISE, FieldFetchBlocked
from django.db.models.functions import RowNumber
from django.test import TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext, isolate_apps
from django.utils import timezone

from angee.base import current_user
from angee.base.current_user import sudo, user_context
from angee.base.models.base import unscoped_compute
from angee.graphql.changes import mutation_tables
from angee.graphql.schemas import Schema, schemas
from angee.iam import writes, zed
from angee.iam.access import access_of
from angee.iam.models import Grant, Group, Role, User, ZedDefinition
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
                Note.objects.create(
                    title="ForgedTime", folder=self.plan.folder, created_at=datetime(2000, 1, 1, tzinfo=UTC)
                )
            forged = Note(title="MutatedTime", folder=self.plan.folder)
            forged.created_at = datetime(2000, 1, 1, tzinfo=UTC)
            with self.assertRaises(PermissionDenied):
                forged.save()
            with self.assertRaises(PermissionDenied):
                Note.objects.create(title="Forged", folder=self.plan.folder, created_by=self.bob)
            with self.assertRaises(PermissionDenied):
                Note.objects.create(title="Injected", folder=self.plan.folder, body="not default")
            # Implicit defaults follow Django's `field.get_default()`, including `None` for a nullable CharField.
            with mock.patch.object(Note._meta, "get_field", return_value=models.CharField(null=True)):
                self.assertTrue(writes.is_default_on_create(Note, "body", None))
                self.assertFalse(writes.is_default_on_create(Note, "body", ""))
            # JSON defaults (`dict`/`list`), custom callables, in-place mutation, and `db_default`.
            json_field = models.JSONField(default=dict)
            with mock.patch.object(Note._meta, "get_field", return_value=json_field):
                untouched = Note(title="J", folder=self.plan.folder)
                untouched._defaults_at_init["body"] = {}
                self.assertTrue(writes.is_default_on_create(Note, "body", {}, untouched))
                self.assertFalse(writes.is_default_on_create(Note, "body", {"x": 1}, untouched))
                self.assertTrue(writes.is_default_on_create(Note, "body", {}))
                self.assertFalse(writes.is_default_on_create(Note, "body", {"x": 1}))
            list_field = models.JSONField(default=list)
            with mock.patch.object(Note._meta, "get_field", return_value=list_field):
                self.assertTrue(writes.is_default_on_create(Note, "body", []))
                self.assertFalse(writes.is_default_on_create(Note, "body", [1]))
            custom_json = models.JSONField(default=lambda: {"seed": 1})
            with mock.patch.object(Note._meta, "get_field", return_value=custom_json):
                untouched = Note(title="Custom", folder=self.plan.folder)
                untouched._defaults_at_init["body"] = {"seed": 1}
                self.assertTrue(writes.is_default_on_create(Note, "body", {"seed": 1}, untouched))
                self.assertFalse(writes.is_default_on_create(Note, "body", {"seed": 2}, untouched))
                self.assertFalse(writes.is_default_on_create(Note, "body", {"seed": 1}))
            db_default_field = models.CharField(max_length=20, db_default="draft")
            with mock.patch.object(Note._meta, "get_field", return_value=db_default_field):
                untouched = Note(title="DbDef", folder=self.plan.folder)
                untouched._defaults_at_init["body"] = DatabaseDefault(models.Value("draft"))
                self.assertTrue(writes.is_default_on_create(Note, "body", "draft", untouched, ("body",)))
                self.assertFalse(writes.is_default_on_create(Note, "body", "published", untouched, ()))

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

    def test_window_filtered_update_updates_all_matching_rows(self) -> None:
        with user_context(self.alice):
            pks = list(Note.objects.filter(created_by=self.alice).order_by("pk").values_list("pk", flat=True)[:4])
            self.assertEqual(len(pks), 4)
            qs = (
                Note.objects.filter(pk__in=pks)
                .annotate(rn=Window(RowNumber(), order_by=F("pk").asc()))
                .filter(rn__gte=2)
            )
            self.assertEqual(qs.update(title="Ranked"), 3)
            updated = dict(Note.objects.filter(pk__in=pks).values_list("pk", "title"))
            self.assertNotEqual(updated[pks[0]], "Ranked")
            self.assertEqual([updated[pk] for pk in pks[1:]], ["Ranked", "Ranked", "Ranked"])

            # Re-check after locking must hit the database again (not reuse `matching`'s cached result).
            Note.objects.filter(pk__in=pks).update(title="Keep")
            real_read = writes.WriteAuthorizer.read
            mutated = False

            def change_before_recheck(authorizer: Any, *args: Any, lock: bool = False, **kwargs: Any) -> Any:
                nonlocal mutated
                if lock and not mutated:
                    mutated = True
                    Note.unscoped.filter(pk=pks[1]).update(title="Concurrent")
                return real_read(authorizer, *args, lock=lock, **kwargs)

            qs_keep = (
                Note.objects.filter(pk__in=pks, title="Keep")
                .annotate(rn=Window(RowNumber(), order_by=F("pk").asc()))
                .filter(rn__gte=2)
            )
            with mock.patch.object(writes.WriteAuthorizer, "read", change_before_recheck):
                self.assertEqual(qs_keep.update(title="AfterLock"), 2)
            after = dict(Note.objects.filter(pk__in=pks).values_list("pk", "title"))
            self.assertEqual(after[pks[1]], "Concurrent")
            self.assertEqual([after[pk] for pk in pks[2:]], ["AfterLock", "AfterLock"])

    @mock.patch("angee.iam.models.grant.MANY", 0)
    def test_grant_proxies_and_concrete_content_types(self) -> None:
        editor = Role.unscoped.get(name="notes/note#editor")
        with user_context(self.admin):
            rule = ZedDefinition.objects.get(name="notes/note").as_zed()
            zed.save(rule.replace("permission share = delete", "permission share = editor"))
            empty = Role.objects.create(name="empty_custom_role")
            group = Group.objects.create(name="ProxyTestGroup")
            proxy_ct = ContentType.objects.get_for_model(Group, for_concrete_model=False)
            self.assertEqual((proxy_ct.app_label, proxy_ct.model), ("iam", "group"))

        # Proxy of Grant must snapshot Grant queries identically to Grant, so it cannot allow itself.
        with isolate_apps("angee.iam"):

            class GrantProxy(Grant):
                class Meta:
                    app_label = "iam"
                    proxy = True

            with user_context(self.bob):
                for write in (
                    lambda: GrantProxy.objects.create(role=editor, user=self.bob, record=self.private),
                    lambda: GrantProxy.objects.bulk_create(
                        [GrantProxy(role=editor, user=self.bob, record=self.private)]
                    ),
                ):
                    with self.assertRaises(PermissionDenied):
                        write()

        # Both clean() and check_write() refuse proxy ContentTypes and empty custom roles on record grants.
        with user_context(self.alice):
            bad_proxy_grant = Grant(role=editor, user=self.bob, content_type=proxy_ct, object_id=group.pk)
            with self.assertRaises(ValidationError):
                bad_proxy_grant.clean()
            bad_empty_grant = Grant(role=empty, user=self.bob, record=self.plan)
            with self.assertRaises(ValidationError):
                bad_empty_grant.clean()
            with self.assertRaises(PermissionDenied):
                Grant.objects.create(role=empty, user=self.bob, record=self.plan)
            # Subquery keys normalize proxy and concrete models consistently.
            access = access_of(self.alice)
            self.assertEqual(access.subquery(Group, "view").key, access.subquery(auth.Group, "view").key)

    def test_revocation_is_separate_from_delegation(self) -> None:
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
            plan_owner_grant = self.plan.grants.create(role=owner, user=self.alice)
            private_owner_grant = self.private.grants.create(role=owner, user=self.alice)

        with user_context(self.bob):
            # Bob has `share` (via `editor`) on `plan`, but not `delete`: cannot grant `owner`, CAN revoke it.
            with self.assertRaises(PermissionDenied):
                self.plan.grants.create(role=owner, user=self.bob)
            plan_owner_grant.delete()
            # Without `share` (on `private`), Bob still cannot revoke grants.
            with self.assertRaises(PermissionDenied):
                private_owner_grant.delete()

    def test_delegation_through_compound_permissions_is_equivalent(self) -> None:
        with user_context(self.admin):
            base_rule = ZedDefinition.objects.get(name="notes/note").as_zed()
            with_boss = base_rule.replace(
                "relation editor: iam/user | iam/group#member",
                "relation editor: iam/user | iam/group#member\n    relation boss: iam/user | iam/group#member",
            )
            rule_compound = (
                with_boss.rstrip("}")
                + "    permission edit = created_by + editor\n"
                + "    permission special = edit & boss\n"
                + "    permission empty = nil\n"
                + "    permission dead = editor & empty\n"
                + "}\n"
            )
            rule_inline = (
                with_boss.rstrip("}")
                + "    permission edit = created_by + editor\n"
                + "    permission special = (created_by + editor) & boss\n"
                + "    permission dead = editor & nil\n"
                + "}\n"
            )
            editor = Role.objects.get(name="notes/note#editor")

        for rule_text in (rule_compound, rule_inline):
            with user_context(self.admin):
                zed.save(rule_text)
                definition = ZedDefinition.objects.get(name="notes/note").parse()
                given = definition.given_by_roles({editor.name})
                self.assertIn("special", given)
                self.assertNotIn("dead", given)
            # Alice is created_by (has `edit` and `share`, lacks `boss` and `special`): must be refused in BOTH forms.
            with user_context(self.alice), self.assertRaises(PermissionDenied):
                self.private.grants.create(role=editor, user=self.bob)

    def test_rejects_obsolete_view_field_rules_on_save(self) -> None:
        with user_context(self.admin):
            rule = ZedDefinition.objects.get(name="notes/note").as_zed()
            with self.assertRaisesMessage(ValidationError, "field-level view masking was removed"):
                zed.save(rule.replace("permission view =", "permission view_body = created_by\n    permission view ="))
            # Non-field domain permissions such as `view_summary` remain valid.
            zed.save(rule.replace("permission view =", "permission view_summary = created_by\n    permission view ="))

    def test_m2m_skips_historical_migration_models(self) -> None:
        # Historical migration model (no current user active): must not raise RuntimeError or PermissionDenied.
        state = ProjectState.from_apps(apps)
        historical_user = state.apps.get_model("iam", "User")
        historical_group = state.apps.get_model("iam", "Group")
        with sudo():
            group = Group.objects.create(name="MigrationGroup")
        h_user = historical_user.objects.get(pk=self.bob.pk)
        h_group = historical_group.objects.get(pk=group.pk)
        h_user.groups.add(h_group)
        h_user.groups.remove(h_group)

        # Live protected model M2M is still enforced.
        with user_context(self.bob), self.assertRaises(PermissionDenied):
            self.bob.groups.add(group)

    def test_stored_computed_fields_ignore_caller_scope_and_caches(self) -> None:
        # 1. Hidden select_related FK: compute sees the real folder without leaking it back onto Bob's instance.
        folder_name_fn = unscoped_compute(lambda self: self.folder.name if self.folder else "")
        with user_context(self.bob):
            note = Note.objects.select_related("folder").get(pk=self.plan.pk)
            self.assertIsNone(note.folder)  # Hidden from Bob.
            self.assertEqual(folder_name_fn(note), "Private")
            # Hidden folder must not leak back onto Bob's cached relation.
            self.assertIsNone(note._state.fields_cache["folder"])
            self.assertIsNone(note.folder)

            # Real save() on Note with a patched computed field reading the hidden folder stores "Private", not "".
            word_count_field: Any = Note._meta.get_field("word_count")
            original = word_count_field._computed["func"]
            word_count_field._computed["func"] = unscoped_compute(
                lambda self: len(self.folder.name) if self.folder else 0
            )
            try:
                note.title = "Plan updated"
                note.save()
            finally:
                word_count_field._computed["func"] = original
            self.assertEqual(note.word_count, len("Private"))
            self.assertIsNone(note.folder)

        # 2. Filtered prefetch_related: compute reads all notes from DB, not only the prefetched subset.
        total_notes_fn = unscoped_compute(lambda self: len(self.notes.all()))
        with sudo():
            private_folder = self.plan.folder
            assert private_folder is not None
            expected_count = Note.unscoped.filter(folder=private_folder).count()
            self.assertGreater(expected_count, 1)
        with user_context(self.alice):
            loaded = Folder.objects.prefetch_related(Prefetch("notes", Note.objects.filter(pk=self.plan.pk))).get(
                pk=private_folder.pk
            )
            self.assertEqual(len(loaded.notes.all()), 1)
            self.assertEqual(total_notes_fn(loaded), expected_count)
            # Caller's prefetch cache stays intact.
            self.assertEqual(len(loaded.notes.all()), 1)
        # Verify BaseModelMetaclass automatically wraps `@computed` functions on BaseModel subclasses.
        self.assertTrue(getattr(Note._meta.get_field("word_count")._computed["func"], "_unscoped", False))  # type: ignore[union-attr]

    def test_subscription_events_preserve_nested_user_context_and_refresh_cache(self) -> None:
        alice, bob = self.alice, self.bob

        @strawberry.type
        class SubQuery:
            ok: bool = True

        @strawberry.type
        class SubSubscription:
            @strawberry.subscription
            async def ticks(self) -> AsyncGenerator[str]:
                with user_context(bob):
                    for step in range(3):
                        seen_before = current_user.cache().get("seen")
                        current_user.cache()["seen"] = step
                        who = current_user.get_current_user()
                        yield f"{step}:{who.username if who else None}:{seen_before}"  # type: ignore[union-attr]

        schema = Schema(query=SubQuery, subscription=SubSubscription)

        async def run() -> tuple[list[Any], str, Any]:
            with user_context(alice):
                current_user.cache()["outer"] = "kept"
                stream = await schema.stream("subscription { ticks }")
                results = [event.data["ticks"] async for event in stream]  # type: ignore[index]
                who_after = current_user.get_current_user()
                return results, who_after.username, current_user.cache().get("outer")  # type: ignore[union-attr]

        results, who_after, outer = asyncio.run(run())
        self.assertEqual(results, ["0:bob:None", "1:bob:None", "2:bob:None"])
        self.assertEqual(who_after, "alice")
        self.assertEqual(outer, "kept")


class SchemaPermissionTests(TransactionTestCase):
    """Tests that create temporary tables with `schema_editor()` (outside TestCase's outer transaction)."""

    def setUp(self) -> None:
        call_command("seed_notes", count=5, verbosity=0)
        with sudo():
            self.admin, self.alice, self.bob = User.objects.order_by("username")
            self.private = Note.objects.filter(folder__name="Private").exclude(title="Plan")[0]

    def test_m2m_skips_ordinary_django_models(self) -> None:
        with isolate_apps("django.contrib.contenttypes"):

            class PlainTag(models.Model):
                name = models.CharField(max_length=50)

                class Meta:
                    app_label = "contenttypes"

                def __str__(self) -> str:
                    return self.name

            class PlainItem(models.Model):
                tags = models.ManyToManyField(PlainTag)

                class Meta:
                    app_label = "contenttypes"

                def __str__(self) -> str:
                    return str(self.pk)

            with connection.schema_editor() as editor:
                editor.create_model(PlainTag)
                editor.create_model(PlainItem)
            try:
                tag = PlainTag.objects.create(name="t")
                item = PlainItem.objects.create()
                item.tags.add(tag)
                item.tags.remove(tag)
            finally:
                with connection.schema_editor() as editor:
                    editor.delete_model(PlainItem)
                    editor.delete_model(PlainTag)

    def test_parent_record_ownership_matches_django_save_parents(self) -> None:
        with isolate_apps("examples.notes"):

            class Doc(Note):
                extra = models.CharField(max_length=20, default="")

                class Meta:
                    abstract = False
                    app_label = "notes"

            class SpecialDoc(Doc):
                detail = models.CharField(max_length=20, default="")

                class Meta:
                    abstract = False
                    app_label = "notes"

            class CustomPkDoc(Note):
                doc_id = models.AutoField(primary_key=True)
                note_ptr = models.OneToOneField(Note, models.CASCADE, parent_link=True)

                class Meta:
                    abstract = False
                    app_label = "notes"

            # 1-level MTI with unset parent pk (`note_ptr_id` only): parent_targets still resolves Note.
            doc = Doc(note_ptr_id=self.private.pk)
            self.assertIsNone(doc.id)
            self.assertEqual(writes.parent_targets(Doc, doc), {Note: (self.private.pk, "note_ptr_id")})

            # 2-level MTI: SpecialDoc(doc_ptr_id=...) resolves both Doc and Note before _save_parents syncs them.
            special = SpecialDoc(doc_ptr_id=self.private.pk)
            self.assertIsNone(special.id)
            self.assertIsNone(special.note_ptr_id)
            self.assertEqual(
                writes.parent_targets(SpecialDoc, special),
                {Doc: (self.private.pk, "doc_ptr_id"), Note: (self.private.pk, "doc_ptr__note_ptr_id")},
            )

            # Custom PK MTI: resolves Note via custom parent_link even when `id` is None.
            custom = CustomPkDoc(note_ptr_id=self.private.pk)
            self.assertIsNone(custom.id)
            self.assertEqual(writes.parent_targets(CustomPkDoc, custom), {Note: (self.private.pk, "note_ptr_id")})

            # Real database check: Bob cannot take over Alice's Note; Alice can; raw=True skips parent checks.
            with connection.schema_editor() as editor:
                editor.create_model(Doc)
            try:
                with user_context(self.bob):
                    authorizer = writes.authorizer_for(Doc)
                    assert authorizer is not None
                    with transaction.atomic(), self.assertRaises(PermissionDenied):
                        list(authorizer.saving_parents(Doc(note_ptr_id=self.private.pk)))
                    with transaction.atomic():
                        self.assertEqual(
                            list(authorizer.saving_parents(Doc(note_ptr_id=self.private.pk), raw=True)), []
                        )
                with user_context(self.alice):
                    authorizer = writes.authorizer_for(Doc)
                    assert authorizer is not None
                    with transaction.atomic():
                        checks = list(authorizer.saving_parents(Doc(note_ptr_id=self.private.pk)))
                    self.assertEqual(len(checks), 1)
            finally:
                with connection.schema_editor() as editor:
                    editor.delete_model(Doc)
