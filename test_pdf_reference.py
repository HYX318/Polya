from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

from pdf_reference import extract_reference
from workspace import Problem


class PDFReferencesTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("pdftotext"), "needs local Poppler")
    def test_actual_pdf_with_page_locations(self):
        pdf = Path(__file__).resolve().parent / "example" / "main.pdf"
        text = extract_reference(pdf.read_bytes())
        self.assertIn("[PDF 第 1 页]", text)
        self.assertIn("monotone", text)

    def test_invalid_and_missing_utility(self):
        with self.assertRaises(Problem):
            extract_reference(b"not a PDF")
        with patch("pdf_reference.shutil.which", return_value=None):
            with self.assertRaisesRegex(Problem, "Poppler"):
                extract_reference(b"%PDF-1.4")
        with patch("pdf_reference.MAX_PDF_BYTES", 6):
            with self.assertRaisesRegex(Problem, "超过"):
                extract_reference(b"%PDF-1.4")

    @unittest.skipUnless(shutil.which("pdftotext"), "needs local Poppler")
    def test_damaged_pdf(self):
        with self.assertRaisesRegex(Problem, "无法提取"):
            extract_reference(b"%PDF-1.4 damaged")
