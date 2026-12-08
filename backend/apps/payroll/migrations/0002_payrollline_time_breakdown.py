# Written by hand (payroll MVP CP-3a, 2026-12-09); `makemigrations --check` confirms it
# matches the models. Additive: new PayrollLine columns, checks and an index only.

from django.db import migrations, models


def refuse_existing_lines(apps, schema_editor):
    """The new columns are required and cannot be derived for old lines.

    There is no production payroll data (decision 2026-12-09). If lines exist,
    stop rather than invent values; the placeholder defaults below are then
    never written to a real row.
    """
    PayrollLine = apps.get_model("payroll", "PayrollLine")
    if PayrollLine.objects.exists():
        raise RuntimeError(
            "payroll.0002 needs an empty payroll_payrollline table: existing lines have no "
            "work date or time breakdown. Delete draft lines (or restore them by hand) first."
        )


class Migration(migrations.Migration):
    dependencies = [
        ("payroll", "0001_initial"),
        ("timekeeping", "0005_batch_item_travel_minutes"),
    ]

    operations = [
        migrations.RunPython(refuse_existing_lines, migrations.RunPython.noop),
        migrations.AddField(
            model_name="payrollline",
            name="work_date",
            field=models.DateField(default="2000-01-01"),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="payrollline",
            name="is_prior_period",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="payrollline",
            name="elapsed_seconds",
            field=models.PositiveIntegerField(default=0),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="payrollline",
            name="lunch_deduction_seconds",
            field=models.PositiveIntegerField(default=0),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="payrollline",
            name="travel_seconds",
            field=models.PositiveIntegerField(default=0),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="payrollline",
            name="payable_seconds",
            field=models.PositiveIntegerField(default=0),
            preserve_default=False,
        ),
        migrations.AddConstraint(
            model_name="payrollline",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    payable_seconds=models.F("elapsed_seconds")
                    - models.F("lunch_deduction_seconds")
                    + models.F("travel_seconds")
                ),
                name="payroll_line_payable_is_elapsed_minus_lunch_plus_travel",
            ),
        ),
        migrations.AddConstraint(
            model_name="payrollline",
            constraint=models.CheckConstraint(
                condition=models.Q(lunch_deduction_seconds__lte=models.F("elapsed_seconds")),
                name="payroll_line_lunch_within_elapsed",
            ),
        ),
        migrations.AddIndex(
            model_name="payrollline",
            index=models.Index(
                fields=["payroll_run", "work_date"], name="payroll_pay_payroll_0bbdd7_idx"
            ),
        ),
    ]
