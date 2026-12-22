#!/usr/bin/env bash

set -eux

REFERENCE_GENOME="$1"
REFERENCE_DATASETS_DIR=${REFERENCE_DATASETS_DIR:-/var/seqr/seqr-reference-data}


case "$REFERENCE_GENOME" in
  GRCh38)
    ;;
  GRCh37)
    ;;
   *)
    echo "Invalid reference genome $REFERENCE_GENOME, should be GRCh37 or GRCh38"
    exit 1
esac

case "$REFERENCE_DATASETS_DIR" in
  "gs://seqr-reference-data")
    echo "Cannot rsync to the authoritative source"
    exit 1
    ;;
    *)
    ;;
esac

if ! [[ "$REFERENCE_DATASETS_DIR" =~ gs://* ]]; then
  mkdir -p "$REFERENCE_DATASETS_DIR"/"$REFERENCE_GENOME";
  if [ -f "$REFERENCE_DATASETS_DIR"/"$REFERENCE_GENOME"/_SUCCESS ]; then
     echo "Skipping rsync because already successful"
     exit 0;
  fi
  # The source bucket is public, so no Google account is needed to copy it to a local directory
  export CLOUDSDK_AUTH_DISABLE_CREDENTIALS=true
else
  result=$(gcloud storage objects describe "$REFERENCE_DATASETS_DIR"/"$REFERENCE_GENOME"/_SUCCESS --no-user-output-enabled || echo 1)
  if [[ "$result" != 1 ]]; then
    echo "Skipping rsync because already successful"
    exit 0;
  fi
fi

gcloud storage rsync -r --delete-unmatched-destination-objects --exclude='.*\.parquet.*' "gs://seqr-reference-data/v3.2/$REFERENCE_GENOME" "$REFERENCE_DATASETS_DIR"/"$REFERENCE_GENOME"
if ! [[ "$REFERENCE_DATASETS_DIR" =~ gs://* ]]; then
  touch "$REFERENCE_DATASETS_DIR"/"$REFERENCE_GENOME"/_SUCCESS
else
  # If a different reference datasets dir is provided, sync vep data to the provided bucket.
  gcloud storage cp "gs://seqr-reference-data/vep_data/loftee-beta/$REFERENCE_GENOME.tar.gz" "$REFERENCE_DATASETS_DIR"/vep_data/loftee-beta/"$REFERENCE_GENOME".tar.gz
  gcloud storage rsync -r --delete-unmatched-destination-objects "gs://seqr-reference-data/vep/$REFERENCE_GENOME" "$REFERENCE_DATASETS_DIR"/vep/"$REFERENCE_GENOME"
  touch _SUCCESS
  gcloud storage cp _SUCCESS "$REFERENCE_DATASETS_DIR"/"$REFERENCE_GENOME"/_SUCCESS
  rm -rf _SUCCESS
fi
