from django.core.management import call_command
from django.test import TestCase

from seqr.models import VariantTagType

HYPOMORPHIC_TAG = {
    "guid": "VTT_hypomorphic",
    "project": None,
    "name": "Hypomorphic",
    "category": "Collaboration",
    "description": "To mark a variant suspected to have a hypomorphic effect, resulting in partial loss of gene function due to reduced activity or stability of the gene product.",
    "color": "#A5673F",
    "order": 15.7,
}


class LoadVariantTagTypesTest(TestCase):

    def test_load_variant_tag_types(self):
        call_command('loaddata', 'variant_tag_types')
        call_command('loaddata', 'variant_tag_types')

        variantTagType = VariantTagType.objects.get(name=HYPOMORPHIC_TAG["name"])
        tag_info = {
            "guid": variantTagType.guid,
            "project": variantTagType.project,
            "name": variantTagType.name,
            "category": variantTagType.category,
            "description": variantTagType.description,
            "color": variantTagType.color,
            "order": variantTagType.order,
        }
        self.assertDictEqual(tag_info, HYPOMORPHIC_TAG)

        tag_names = list(VariantTagType.objects.filter(project__isnull=True).order_by('order').values_list('name', flat=True))
        tag_index = tag_names.index(HYPOMORPHIC_TAG["name"])
        self.assertListEqual(tag_names[tag_index - 1:tag_index + 2], ['Multi-Nucleotide Variant', 'Hypomorphic', 'Analyst high priority'])
