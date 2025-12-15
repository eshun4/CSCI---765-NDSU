# cli.py
"""
Command-line interface for the AI Training Dataset Management System.

Depends on:
  - Typer (pip install typer[all])
  - psycopg2, anf functions from the service.py file.

This CLI provides the following commands:
  - add_dataset
  - add_version
  - ingest_csv_with_logging
  - list_sample_columns
  - query_samples
  - export_to_csv
"""


import json
from typing import Optional
import typer
from service import (add_dataset, add_version, ingest_csv_with_logging, list_sample_columns,query_samples, export_to_csv)

main = typer.Typer(help="AI Training Dataset Management System CLI")


"""
Helper functions below

"""

def _parse_filters(filters_json):
    """
    Parse filters from the CLI.

    """
    if not filters_json:
        return {}

    # First, try JSON normally
    try:
        data = json.loads(filters_json)
        if not isinstance(data, dict):
            raise ValueError("Only JSON objects are allowed for --filters.")
        return data
    except json.JSONDecodeError:
        # Fallback: parse "col_5=Iris-setosa,col_1_gte=5.0" style
        text = filters_json.strip()

        # If someone typed {col_5=..., col_1_gte=...}, strip outer braces
        if text.startswith("{") and text.endswith("}"):
            text = text[1:-1]

        result: dict = {}
        if not text:
            return result

        parts = text.split(",")
        for part in parts:
            part = part.strip()
            if not part:
                continue
            if "=" not in part:
                raise typer.BadParameter(
                    f"Invalid filter segment {part!r}. Expected key=value pairs separated by commas."
                )
            key, value = part.split("=", 1)
            key = key.strip()
            value = value.strip()

            # Try to interpret numbers; if it fails, treat as string
            try:
                if "." in value:
                    num = float(value)
                    result[key] = num
                else:
                    num = int(value)
                    result[key] = num
            except ValueError:
                result[key] = value

        return result



"""
Commands for the Command Line Interface below.

"""
# Command to add the dataset on the CLI
@main.command("add-dataset") #Specify the command name
def add_dataset_cmd(
    dset_name: str = typer.Argument(..., help="Dataset name here must be unique."), # Specifies the argument
    form: str = typer.Option("structured","--form", "-f", help="Data form can only be: structured | semi-structured | unstructured",), #Specifies the option to choose the form of the dataset
    source_url: Optional[str] = typer.Option(None, "--source-url",help="Optional source URL or description of origin.",), #Specifies the option to choose the source url
    has_missing: Optional[bool] = typer.Option(None, "--has-missing", help="WHether the dataset has any missing values.",),
    instances: Optional[int] = typer.Option(None, "--instances", help="Approximate number of rows/instances.",),
    features: Optional[int] = typer.Option(None,"--features",help="Approximate number of features/columns.",),
    ):
    """
    Insert or update a dataset metadata row.
    Here it uses dset_name as the unique identifier.
    """
    row = add_dataset(dset_name=dset_name, form=form, source_url=source_url,has_missing=has_missing,instances=instances, features=features,)
    typer.echo("Dataset inserted:") #Insert specific dataset
    typer.echo(row) #Print the dataset row


@main.command("add-version")#Specify the command name
def add_version_cmd(
    dset_name: str = typer.Argument(..., help="Dataset name already exists."),
    semver: str = typer.Argument(..., help="Semantic version(string), e.g. 1.0.0."),
    changelog: Optional[str] = typer.Option(None, "--changelog", "-m", help="Optional description/changelog for this version",
    ),):
    """
    This inserts or updates or inserts a version row for a given dataset.
    It uses (dset_name, semver) as the unique identifier.
    """
    ver_row = add_version(dset_name=dset_name,semver=semver, changelog=changelog,)
    typer.echo(f"Version inserted/updated for {dset_name} {semver}:")
    typer.echo(ver_row)


@main.command("ingest-csv")#Specify the command name
def ingest_csv_cmd(
    dset_name: str = typer.Argument(..., help="Dataset name exists."),
    semver: str = typer.Argument(..., help="Version exists."),
    csv_path: str = typer.Argument(..., help="The Path to the CSV file to upload."),
    batch_size: int = typer.Option(1000,"--batch-size","-b",help="Number of rows per the insert bacth.",),
    has_header: bool = typer.Option(True,"--has-header/--no-header",help="DOes the CSV file include a header row?",),
    user_id: Optional[int] = typer.Option(None,"--user-id", help="Optional user_id (from users table) to attribute this ingest to.",),
):
    """
    Ingest a CSV file into samples for a given dataset+version.

    Uses ingest_csv_with_logging:
      - Inserts rows into samples as JSONB blob
      - Logs the process into ingest_logs
      - Creates audit_log entries of whether it was successful or not (success/failure)
    """
    inserted_rows = ingest_csv_with_logging(dset_name=dset_name, semver=semver,csv_path=csv_path, batch_size=batch_size,has_header=has_header, user_id=user_id,)
    typer.echo(f"Ingested {inserted_rows} rows into samples.")


@main.command("list-columns") #specify the command name
def list_columns_cmd(
    dset_name: str = typer.Argument(..., help="The name of the dataset."),
    semver: str = typer.Argument(..., help="Dataset Version."),
    sample_limit: int = typer.Option(10,"--limit","-n",help="The number of samples to inspect for the keys.",
    ),
):
    """
    Here it inspects a few sample rows and lists all observed column keys.

    The generic columns that exist for ANY dataset/version can be useful to see here, because
    the samples are stored as JSONB blobs.
    """
    columns = list_sample_columns(dset_name, semver, sample_limit=sample_limit) #columns observed
    typer.echo(f"Observed keys for {dset_name} {semver}:") # print the observed keys
    for c in sorted(columns): #print each column in this iteration
        typer.echo(f"  - {c}") #print


@main.command("query") #specify the command name
def query_cmd(dset_name: str = typer.Argument(..., help="Dataset name."),
    semver: str = typer.Argument(..., help="Version."), filters_json: Optional[str] = typer.Option(None, "--filters", "-F", help=("JSON object describing filters, e.g. "'\'{"col_5": "Iris-setosa", "col_1_gte": 5.0}\''),
    ),
    limit: int = typer.Option(50,"--limit","-n",help="Max number of rows it returns.",),
    ):
    """
    Query samples for a dataset and data version with simple filters and print rows.
    """
    filters = _parse_filters(filters_json)
    rows = query_samples(dset_name=dset_name,semver=semver,filters=filters,limit=limit,) #get rows
    typer.echo(f"Returned {len(rows)} row(s).") #printed number of rows
    for i, row in enumerate(rows, start=1): #iterate through rows and print the rows
        typer.echo(f"Row {i}: {row}")


@main.command("export") #command name her
def export_cmd(
    dset_name: str = typer.Argument(..., help="Dataset name."),
    semver: str = typer.Argument(..., help="Dataset version."),
    out_path: str = typer.Argument(..., help="Output CSV path will be created/overwritten"), 
    filters_json: Optional[str] = typer.Option(None,"--filters","-F",help=("JSON object describing the filters to select subset, e.g. "'\'{"col_5": "Iris-setosa", "col_1_gte": 5.0}\''),),
    limit: int = typer.Option(10000,"--limit","-n",help="Maximum number of rows you want to export.",),
    user_id: Optional[int] = typer.Option(None,"--user-id", help="Optional user_id (from users table) to attribute the users export to.",
    ),
):
    """
    Export a filtered subset of samples to the CSV.
    Uses export_to_csv under the hood and then it logs an audit_log entry.
    """
    filters = _parse_filters(filters_json)
    exported = export_to_csv(dset_name=dset_name,semver=semver,filters=filters,out_path=out_path,limit=limit,user_id=user_id,)
    typer.echo(f"Exported {exported} row(s) to {out_path}.")


# Entry point
if __name__ == "__main__":
    main() #call application

