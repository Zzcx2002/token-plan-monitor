#![forbid(unsafe_code)]

//! Non-generic stable sort engine compiled once to prevent `core::slice::sort`
//! monomorphization bloat across `tpm-core` and `tpm-win`.

use std::cmp::Ordering;

#[inline(never)]
fn sort_perm_small(perm: &mut [usize], cmp: &mut dyn FnMut(usize, usize) -> Ordering) {
    let len = perm.len();
    for i in 1..len {
        let cur = perm[i];
        let mut j = i;
        while j > 0 && cmp(perm[j - 1], cur) == Ordering::Greater {
            perm[j] = perm[j - 1];
            j -= 1;
        }
        perm[j] = cur;
    }
}

#[inline(never)]
fn sort_perm_large(len: usize, cmp: &mut dyn FnMut(usize, usize) -> Ordering) -> Vec<usize> {
    let mut perm: Vec<usize> = (0..len).collect();
    let mut start = 0usize;
    while start < len {
        let end = start.saturating_add(16).min(len);
        sort_perm_small(&mut perm[start..end], cmp);
        start = end;
    }
    let mut scratch = vec![0usize; len];
    let mut width = 16usize;
    while width < len {
        let mut left = 0usize;
        while left < len {
            let mid = left.saturating_add(width).min(len);
            let right = mid.saturating_add(width).min(len);
            let (mut i, mut j, mut k) = (left, mid, left);
            while i < mid && j < right {
                if cmp(perm[i], perm[j]) != Ordering::Greater {
                    scratch[k] = perm[i];
                    i += 1;
                } else {
                    scratch[k] = perm[j];
                    j += 1;
                }
                k += 1;
            }
            while i < mid {
                scratch[k] = perm[i];
                i += 1;
                k += 1;
            }
            while j < right {
                scratch[k] = perm[j];
                j += 1;
                k += 1;
            }
            perm[left..right].copy_from_slice(&scratch[left..right]);
            left = right;
        }
        width = width.saturating_mul(2);
    }
    perm
}

#[inline(never)]
fn apply_perm_slices(
    swap: &mut dyn FnMut(usize, usize),
    perm: &[usize],
    at: &mut [usize],
    pos: &mut [usize],
) {
    let len = perm.len();
    for i in 0..len {
        at[i] = i;
        pos[i] = i;
    }
    for i in 0..len {
        let want = perm[i];
        let cur = at[i];
        if cur == want {
            continue;
        }
        let j = pos[want];
        swap(i, j);
        at[i] = want;
        at[j] = cur;
        pos[want] = i;
        pos[cur] = j;
    }
}

#[allow(clippy::large_enum_variant)]
enum SortPerm {
    Small([usize; 32], usize),
    Large(Vec<usize>),
}

#[inline(never)]
fn build_perm(len: usize, cmp: &mut dyn FnMut(usize, usize) -> Ordering) -> SortPerm {
    if len <= 32 {
        let mut perm = [0usize; 32];
        for (i, slot) in perm[..len].iter_mut().enumerate() {
            *slot = i;
        }
        sort_perm_small(&mut perm[..len], cmp);
        SortPerm::Small(perm, len)
    } else {
        SortPerm::Large(sort_perm_large(len, cmp))
    }
}

#[inline(never)]
fn apply_perm(perm: SortPerm, swap: &mut dyn FnMut(usize, usize)) {
    match perm {
        SortPerm::Small(arr, len) => {
            let mut at = [0usize; 32];
            let mut pos = [0usize; 32];
            apply_perm_slices(swap, &arr[..len], &mut at[..len], &mut pos[..len]);
        }
        SortPerm::Large(vec) => {
            let len = vec.len();
            let mut at = vec![0usize; len];
            let mut pos = vec![0usize; len];
            apply_perm_slices(swap, &vec, &mut at, &mut pos);
        }
    }
}

/// Stable in-place sort using a single non-generic permutation engine.
pub fn sort_by<T, F>(slice: &mut [T], mut cmp: F)
where
    F: FnMut(&T, &T) -> Ordering,
{
    let len = slice.len();
    if len <= 1 {
        return;
    }
    let perm = build_perm(len, &mut |a, b| cmp(&slice[a], &slice[b]));
    apply_perm(perm, &mut |a, b| slice.swap(a, b));
}

/// Stable in-place sort by extracted key using [`sort_by`].
pub fn sort_by_key<T, K, F>(slice: &mut [T], mut key: F)
where
    K: Ord,
    F: FnMut(&T) -> K,
{
    sort_by(slice, |a, b| key(a).cmp(&key(b)));
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn small_sort_handles_edge_sizes_and_reverse() {
        for n in [0usize, 1, 2, 3, 15, 16, 17, 31, 32, 33, 64, 128, 512] {
            let mut data: Vec<usize> = (0..n).rev().collect();
            sort_by(&mut data, |a, b| a.cmp(b));
            let expected: Vec<usize> = (0..n).collect();
            assert_eq!(data, expected, "reverse failed for n={n}");
        }
    }

    #[test]
    fn small_sort_is_strictly_stable_with_duplicates() {
        for n in [2usize, 16, 32, 33, 128, 512] {
            let mut data: Vec<(u32, usize)> =
                (0..n).map(|i| (((i * 7 + 3) % 5) as u32, i)).collect();
            let mut expected = data.clone();
            expected.sort_by_key(|x| x.0);
            sort_by_key(&mut data, |x| x.0);
            assert_eq!(data, expected, "stability mismatch for n={n}");
        }
    }

    #[test]
    fn small_sort_handles_all_equal_and_already_sorted() {
        let mut eq = vec![42i32; 40];
        sort_by(&mut eq, |a, b| a.cmp(b));
        assert!(eq.iter().all(|&x| x == 42));

        let mut sorted: Vec<i32> = (-25..25).collect();
        sort_by(&mut sorted, |a, b| a.cmp(b));
        let expected: Vec<i32> = (-25..25).collect();
        assert_eq!(sorted, expected);
    }
}
