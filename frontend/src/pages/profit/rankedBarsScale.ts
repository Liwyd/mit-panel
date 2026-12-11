/**
 * Calculate a shared zero-based scale for signed horizontal bars.
 *
 * Keeping this math outside the React component makes the accounting meaning
 * explicit and keeps rendering from silently turning negative adjustments into
 * zero-width bars.
 */
export interface SignedBarScale {
    min: number
    max: number
    range: number
    zeroPercent: number
}

export interface SignedBarGeometry {
    leftPercent: number
    widthPercent: number
    negative: boolean
}

export function signedBarScale(values: readonly number[]): SignedBarScale {
    const finite = values.filter(Number.isFinite)
    const min = Math.min(0, ...(finite.length ? finite : [0]))
    const max = Math.max(0, ...(finite.length ? finite : [0]))
    const range = Math.max(1, max - min)
    return {
        min,
        max,
        range,
        zeroPercent: ((0 - min) / range) * 100,
    }
}

export function signedBarGeometry(value: number, scale: SignedBarScale): SignedBarGeometry {
    const safeValue = Number.isFinite(value) ? value : 0
    const widthPercent = (Math.abs(safeValue) / scale.range) * 100
    return {
        leftPercent: safeValue < 0 ? scale.zeroPercent - widthPercent : scale.zeroPercent,
        widthPercent,
        negative: safeValue < 0,
    }
}
