//TEAM_AXIS

+flag (F): team(200) 
  <-
  .create_control_points(F,25,3,C);
  +control_points(C);
  .length(C,L);
  +total_control_points(L);
  +patrolling;
  +patroll_point(0);
  .print("Got control points").


+target_reached(T): patrolling & team(200) 
  <-
  .print("AMMOPACK!");
  .reload;
  ?patroll_point(P);
  -+patroll_point(P+1);
  -target_reached(T).

+patroll_point(P): total_control_points(T) & P<T 
  <-
  ?control_points(C);
  .nth(P,C,A);
  .goto(A).

+patroll_point(P): total_control_points(T) & P==T
  <-
  -patroll_point(P);
  +patroll_point(0).


//TEAM_ALLIED 

+flag (F): team(100) 
  <-
  .goto(F).

+flag_taken: team(100) 
  <-
  .print("In ASL, TEAM_ALLIED flag_taken");
  ?base(B);
  +returning;
  .goto(B);
  -exploring.

+heading(H): exploring
  <-
  .reload;
  .wait(2000);
  .turn(0.375).

//+heading(H): returning
//  <-
//  .print("returning").

+target_reached(T): team(100)
  <- 
  .print("target_reached");
  +exploring;
  .turn(0.375).

// An enemy in sight starts the attack, which goes on while there is any enemy in sight:
// +enemies_in_fov is an event (an enemy came into view or changed), not a state.
+enemies_in_fov(ID,Type,Angle,Distance,Health,Position): not attacking
  <-
  !engage.

// While attacking, the context above discards the events at no cost. Several enemies can
// come into view in the same cycle, before any of them adds attacking: the goal checks it
// again, so a single attack starts.
+!engage: attacking.

+!engage
  <-
  +attacking;
  !attack.

+!attack: enemies_in_fov(ID,Type,Angle,Distance,Health,Position)
  <-
  .shoot(3,Position);
  .wait(200);
  !attack.

+!attack
  <-
  -attacking.
