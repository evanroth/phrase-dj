// Atomic values for macOS 14. The engine was written with Swift's Synchronization.Atomic, which needs macOS 15.
// This type keeps that name and the methods the engine uses (load, store, exchange, add, subtract,
// compareExchange, with the same orderings), built on Apple's swift-atomics (Apache 2.0), which runs on older
// macOS. Lock-free like the original: ManagedAtomic is one heap cell made once at init; loads and stores don't
// allocate, so it's safe on the audio thread.
//
// swift-atomics needs each ordering written out at the call (a constant), so every method picks the matching
// call with a switch. Callers always pass a constant (.relaxed, .acquiring…), and the methods are inlined, so the
// switch folds away and each call compiles to the one atomic instruction.
@_exported import Atomics

public struct Atomic<Value: AtomicValue>: @unchecked Sendable where Value.AtomicRepresentation.Value == Value {
    @usableFromInline let cell: ManagedAtomic<Value>

    @inlinable public init(_ initialValue: Value) { cell = ManagedAtomic(initialValue) }

    @inlinable @inline(__always)
    public func load(ordering: AtomicLoadOrdering) -> Value {
        if ordering == .relaxed { return cell.load(ordering: .relaxed) }
        if ordering == .acquiring { return cell.load(ordering: .acquiring) }
        return cell.load(ordering: .sequentiallyConsistent)
    }

    @inlinable @inline(__always)
    public func store(_ desired: Value, ordering: AtomicStoreOrdering) {
        if ordering == .relaxed { cell.store(desired, ordering: .relaxed); return }
        if ordering == .releasing { cell.store(desired, ordering: .releasing); return }
        cell.store(desired, ordering: .sequentiallyConsistent)
    }

    @discardableResult @inlinable @inline(__always)
    public func exchange(_ desired: Value, ordering: AtomicUpdateOrdering) -> Value {
        if ordering == .relaxed { return cell.exchange(desired, ordering: .relaxed) }
        if ordering == .acquiring { return cell.exchange(desired, ordering: .acquiring) }
        if ordering == .releasing { return cell.exchange(desired, ordering: .releasing) }
        if ordering == .acquiringAndReleasing { return cell.exchange(desired, ordering: .acquiringAndReleasing) }
        return cell.exchange(desired, ordering: .sequentiallyConsistent)
    }

    @discardableResult @inlinable @inline(__always)
    public func compareExchange(expected: Value, desired: Value, ordering: AtomicUpdateOrdering)
        -> (exchanged: Bool, original: Value) {
        if ordering == .relaxed { return cell.compareExchange(expected: expected, desired: desired, ordering: .relaxed) }
        if ordering == .acquiring { return cell.compareExchange(expected: expected, desired: desired, ordering: .acquiring) }
        if ordering == .releasing { return cell.compareExchange(expected: expected, desired: desired, ordering: .releasing) }
        if ordering == .acquiringAndReleasing {
            return cell.compareExchange(expected: expected, desired: desired, ordering: .acquiringAndReleasing)
        }
        return cell.compareExchange(expected: expected, desired: desired, ordering: .sequentiallyConsistent)
    }
}

extension Atomic where Value: AtomicInteger {
    /// Wrapping add, like Synchronization's: returns the value before and after.
    @discardableResult @inlinable @inline(__always)
    public func add(_ operand: Value, ordering: AtomicUpdateOrdering) -> (oldValue: Value, newValue: Value) {
        let old: Value
        if ordering == .relaxed { old = cell.loadThenWrappingIncrement(by: operand, ordering: .relaxed) }
        else if ordering == .acquiring { old = cell.loadThenWrappingIncrement(by: operand, ordering: .acquiring) }
        else if ordering == .releasing { old = cell.loadThenWrappingIncrement(by: operand, ordering: .releasing) }
        else if ordering == .acquiringAndReleasing {
            old = cell.loadThenWrappingIncrement(by: operand, ordering: .acquiringAndReleasing)
        } else { old = cell.loadThenWrappingIncrement(by: operand, ordering: .sequentiallyConsistent) }
        return (old, old &+ operand)
    }

    /// Wrapping subtract, like Synchronization's: returns the value before and after.
    @discardableResult @inlinable @inline(__always)
    public func subtract(_ operand: Value, ordering: AtomicUpdateOrdering) -> (oldValue: Value, newValue: Value) {
        let old: Value
        if ordering == .relaxed { old = cell.loadThenWrappingDecrement(by: operand, ordering: .relaxed) }
        else if ordering == .acquiring { old = cell.loadThenWrappingDecrement(by: operand, ordering: .acquiring) }
        else if ordering == .releasing { old = cell.loadThenWrappingDecrement(by: operand, ordering: .releasing) }
        else if ordering == .acquiringAndReleasing {
            old = cell.loadThenWrappingDecrement(by: operand, ordering: .acquiringAndReleasing)
        } else { old = cell.loadThenWrappingDecrement(by: operand, ordering: .sequentiallyConsistent) }
        return (old, old &- operand)
    }
}
