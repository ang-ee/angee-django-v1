"""`manage.py seed_notes` fills a project with notes to try it out. It needs `iam`, for users who share them."""

import random
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandParser
from django.db import transaction
from django.utils import lorem_ipsum

from angee.base.current_user import sudo, user_context
from angee.iam.models import Group, Role, User
from examples.notes.models import Folder, Note


class Command(BaseCommand):
    help = "Adds the users admin, alice and bob, with folders and notes that they share."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--count", type=int, default=100, help="How many notes to add.")
        parser.add_argument("--seed", type=int, default=1, help="The same number gives the same notes.")

    @transaction.atomic
    def handle(self, *args: Any, count: int, seed: int, **options: Any) -> None:
        random.seed(seed)  # `lorem_ipsum` uses it too.
        with sudo():
            self.user("admin", is_admin=True)
            alice, bob = self.user("alice"), self.user("bob")
            team, _ = Group.objects.get_or_create(name="team")
            team.user_set.add(bob)
            folder_viewer = Role.objects.get(name="notes/folder#viewer")
            folder_editor = Role.objects.get(name="notes/folder#editor")
            note_editor = Role.objects.get(name="notes/note#editor")

        with user_context(alice):
            handbook, _ = Folder.objects.get_or_create(name="Handbook", parent=None)
            engineering, _ = Folder.objects.get_or_create(name="Engineering", parent=handbook)
            backend, _ = Folder.objects.get_or_create(name="Backend", parent=engineering)
            private, _ = Folder.objects.get_or_create(name="Private", parent=None)
            plan, _ = Note.objects.get_or_create(title="Plan", folder=private)
            handbook.grants.get_or_create(role=folder_viewer, group=team)  # And everything below it.
            plan.grants.get_or_create(role=note_editor, user=bob)  # Only this note.
        with user_context(bob):
            ideas, _ = Folder.objects.get_or_create(name="Ideas", parent=None)
            ideas.grants.get_or_create(role=folder_editor, user=alice)

        places = [
            (alice, handbook),
            (alice, engineering),
            (alice, backend),
            (alice, private),
            (alice, ideas),
            (bob, ideas),
        ]
        for number, (user, folder) in enumerate(places):
            notes = [self.note(folder) for _ in range(number, count, len(places))]
            with user_context(user):
                Note.objects.bulk_create(notes)
        password = "The password is the name." if settings.DEBUG else "They have no password, because DEBUG is off."
        self.stdout.write(f"Added {count} notes for admin, alice and bob. {password}")

    def user(self, name: str, is_admin: bool = False) -> User:
        if user := User.objects.filter(username=name).first():
            return user
        create = User.objects.create_superuser if is_admin else User.objects.create_user
        return create(name, f"{name}@example.com", name if settings.DEBUG else None)

    def note(self, folder: Folder) -> Note:
        title = lorem_ipsum.words(random.randint(2, 5), common=False).capitalize()
        body = "\n\n".join(lorem_ipsum.paragraphs(2, common=False))
        return Note(title=title, body=body, folder=folder, status=random.choice(Note.Status.values))
