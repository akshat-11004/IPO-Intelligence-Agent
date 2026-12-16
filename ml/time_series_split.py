from datetime import timedelta

from ml.dataset_builder import OUTCOME_COLUMNS


def known_label(row, target):
    if target == "thirty_day_classifier":
        return row.outcomes.thirty_day_train_at
    return row.outcomes.listing_known_at


def labelled_rows(dataset, target):
    from ml.feature_engineering import observed

    return [row for row in sorted(dataset.rows, key=lambda item: item.prediction_cutoff)
            if getattr(row.outcomes, OUTCOME_COLUMNS[target]) is not None and known_label(row, target)
            and known_label(row, target) <= dataset.built_at and observed(row.features)]


def before(older, newer, target, embargo_days):
    if not newer:
        return []
    boundary = newer[0].prediction_cutoff - timedelta(days=embargo_days)
    return [row for row in older if known_label(row, target) < boundary]


def periods(rows, target, embargo_days):
    dates = sorted({row.prediction_cutoff.date() for row in rows})
    if len(dates) < 4:
        return (), (), (), ()
    cuts = [dates[int(len(dates) * fraction)] for fraction in (.55, .70, .85)]
    if len(dates) < 8:
        cuts = [dates[-2], dates[-2], dates[-1]]
    groups = [[], [], [], []]
    for row in rows:
        groups[sum(row.prediction_cutoff.date() >= cut for cut in cuts)].append(row)
    train, calibration, validation, test = groups
    if not before(validation, test, target, embargo_days):
        # Keep the test boundary fixed. Repartition only outcomes mature before that boundary.
        pool = before(train + calibration + validation, test, target, embargo_days)
        days = sorted({item.prediction_cutoff.date() for item in pool})
        if len(days) >= 4:
            boundary = days[int(.75 * len(days))]
            calibration_start = days[int(.55 * len(days))]
            train = [row for row in pool if row.prediction_cutoff.date() < calibration_start]
            calibration = [row for row in pool if calibration_start <= row.prediction_cutoff.date() < boundary]
            validation = [row for row in pool if row.prediction_cutoff.date() >= boundary]
    train = before(train, calibration or validation, target, embargo_days)
    calibration = before(calibration, validation, target, embargo_days)
    validation = before(validation, test, target, embargo_days)
    return train, calibration, validation, test


def expanding(rows, target, embargo_days):
    dates = sorted({row.prediction_cutoff.date() for row in rows})
    if len(dates) < 8:
        return
    boundaries = [dates[int(len(dates) * fraction)] for fraction in (.50, .67, .83)]
    for index, boundary in enumerate(boundaries):
        end = boundaries[index + 1] if index + 1 < len(boundaries) else None
        valid = [row for row in rows if row.prediction_cutoff.date() >= boundary
                 and (end is None or row.prediction_cutoff.date() < end)]
        older = [row for row in rows if row.prediction_cutoff.date() < boundary]
        yield before(older, valid, target, embargo_days), valid
