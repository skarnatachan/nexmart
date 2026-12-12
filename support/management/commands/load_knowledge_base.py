from django.core.management.base import BaseCommand

from support.rag import collection, load_documents


class Command(BaseCommand):
    help = "Load the PDFs in support/documents/ into the ChromaDB knowledge base."

    def handle(self, *args, **options):
        before = collection.count()
        load_documents()
        after = collection.count()
        self.stdout.write(self.style.SUCCESS(f"Knowledge base: {before} -> {after} chunks"))
